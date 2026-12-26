"""Wire a live session to the real cluster and the real agent.

Everything the session needs from the outside world is built here, once: the preflight,
the chaos apply, the observation that proves the fault is there, the agent run under a
meter, the guarded dry run, the prompt log and the private records. Keeping it in one
place is what lets `session.run_session` be tested with fakes.
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

from evolv.eval import artifacts
from evolv.eval.cleanup import cleanup as cleanup_ns
from evolv.eval.dryrun import argv_for
from evolv.eval.dryrun import run as run_dry
from evolv.eval.harness import Meter, RunRecord
from evolv.eval.kubectl import PROBE_SCRIPT, Runner
from evolv.eval.observation import (
    all_pods_ready,
    hpa_condition,
    ingress_backend_problem,
    ready_replicas,
    replicas_short,
    target_deployment,
)
from evolv.eval.preflight import check_identity, check_run_binding
from evolv.eval.promptlog import PromptLog
from evolv.eval.session import Deps


def kubectl(context: str, *args: str, stdin: str | None = None) -> subprocess.CompletedProcess:
    """The one kubectl path: the argv shape is checked before anything runs."""
    from evolv.eval import kubectl as kube

    return kube.run(context, list(args), stdin)


def exists(context: str, name: str) -> bool:
    proc = kubectl(context, "get", "namespace", name, "-o", "name")
    return proc.returncode == 0


def apply(context: str, manifests: list[dict]) -> None:
    """Apply a staged scenario; on a failure, delete the run's namespaces."""
    from evolv.eval.stage import apply_all

    def run(argv: list[str]):
        # The manifest is the last element and goes on stdin only: `from_argv`
        # separates it, so it can never become a positional argument.
        return Runner(context)(argv)

    apply_all(context, manifests, run=run, cleanup=lambda _applied: _cleanup_run(context))


def _items(context: str, ns: str, resource: str) -> list[dict]:
    import json

    proc = kubectl(context, "get", resource, "-n", ns, "-o", "json")
    if proc.returncode != 0:
        return []
    return json.loads(proc.stdout or "{}").get("items") or []


def _pods(entry: dict, items: list[dict]) -> dict:
    waiting = reason = ""
    for pod in items:
        for status in (pod.get("status") or {}).get("containerStatuses") or []:
            waiting = waiting or (
                (status.get("state", {}).get("waiting", {}) or {}).get("reason", "")
            )
            last = (status.get("lastState") or {}).get("terminated") or {}
            reason = reason or last.get("reason", "")
    from datetime import UTC, datetime

    first = items[0] if items else {}
    status = first.get("status") or {}
    started = status.get("startTime")
    not_ready_for = None
    if started and status.get("phase") == "Running":
        try:
            then = datetime.fromisoformat(str(started).replace("Z", "+00:00"))
            not_ready_for = int((datetime.now(UTC) - then).total_seconds())
        except ValueError:
            not_ready_for = None
    return {
        "waiting_reason": waiting,
        "terminated_reason": reason,
        "pod_phase": status.get("phase", ""),
        "not_ready_for_s": not_ready_for,
    }


def _endpoints(entry: dict, items: list[dict]) -> dict:
    # The scenario's own Service, not every Endpoints object in the namespace: a
    # namespace with two Services would otherwise be judged on the wrong one.
    wanted = entry.get("target", "").split("/")[-1]
    ours = [ep for ep in items if (ep.get("metadata") or {}).get("name") == wanted] or items
    return {
        "endpoints_empty": bool(ours)
        and all(not any(s.get("addresses") for s in (ep.get("subsets") or [])) for ep in ours)
    }


def _rollout(items: list[dict]) -> dict:
    condition = ""
    for deployment in items:
        for c in (deployment.get("status") or {}).get("conditions") or []:
            if c.get("reason") == "ProgressDeadlineExceeded":
                condition = "ProgressDeadlineExceeded"
    return {"condition": condition}


def _policy_enforced(context: str, ns: str) -> dict:
    """The deny is in force: the web pods are ready, and the client cannot reach them.

    A NetworkPolicy object existing is not the same as it being enforced. This asks the
    cluster: a pod in the scenario's own client Deployment tries the Service, and only a
    refused connection counts. The exec is confined to `agent-chaos-*` and to the one
    probe in `kubectl.PROBE_SCRIPTS`.
    """
    deployments = _items(context, ns, "deployments")
    web = next((d for d in deployments if (d.get("metadata") or {}).get("name") == "web"), {})
    if ready_replicas(web) < 1:
        return {"policy_enforced": False, "policy_detail": "the web pods are not ready yet"}
    proc = kubectl(context, "exec", "-n", ns, "deploy/client", "--", "sh", "-c", PROBE_SCRIPT)
    if proc.returncode != 0 and "not found" in (proc.stderr or ""):
        return {"policy_enforced": False, "policy_detail": "no client pod to probe from"}
    return {
        "policy_enforced": proc.returncode != 0,
        "policy_detail": (proc.stderr or proc.stdout or "").strip()[:120],
    }


def observe(context: str, ns: str, entry: dict) -> dict:
    """What the cluster shows for the precondition this scenario declares.

    Only the keys the precondition names are computed: a poll that asks about an
    ImagePullBackOff should not also read Ingresses and HorizontalPodAutoscalers.
    """
    # `x_at_least` asks for `x`: the comparison is the precondition's business, not the
    # observation's.
    wanted = {k.removesuffix("_at_least") for k in (entry.get("precondition") or {})}
    out: dict = {}
    if wanted & {"waiting_reason", "terminated_reason", "pod_phase", "not_ready_for_s"}:
        out |= _pods(entry, _items(context, ns, "pods"))
    if "pvc_phase" in wanted:
        pvcs = _items(context, ns, "pvc")
        out["pvc_phase"] = (pvcs[0].get("status") or {}).get("phase", "") if pvcs else ""
    if "endpoints_empty" in wanted:
        out |= _endpoints(entry, _items(context, ns, "endpoints"))
    if wanted & {"condition", "ready_replicas", "desired_replicas_short"}:
        deployments = _items(context, ns, "deployments")
        if "condition" in wanted:
            out |= _rollout(deployments)
        deployment = target_deployment(deployments, entry.get("target", ""))
        if "ready_replicas" in wanted:
            out["ready_replicas"] = ready_replicas(deployment)
        if "desired_replicas_short" in wanted:
            out["desired_replicas_short"] = replicas_short(deployment)
    if "all_ready" in wanted:
        out["all_ready"] = all_pods_ready(_items(context, ns, "pods"))
    if "ingress_backend_missing" in wanted:
        problem = ingress_backend_problem(
            _items(context, ns, "ingresses"),
            _items(context, ns, "services"),
            _items(context, ns, "endpoints"),
        )
        out |= {"ingress_backend_missing": bool(problem), "ingress_detail": problem}
    if "job_failed" in wanted:
        out["job_failed"] = _job_failed(_items(context, ns, "jobs"))
    if wanted & {"init_state", "pod_initialized"}:
        pods = _items(context, ns, "pods")
        first = pods[0] if pods else {}
        status = first.get("status") or {}
        if "init_state" in wanted:
            out["init_state"] = _init_state(status)
        if "pod_initialized" in wanted:
            out["pod_initialized"] = any(
                c.get("type") == "Initialized" and str(c.get("status")) == "True"
                for c in status.get("conditions") or []
            )
    if "hpa_condition" in wanted:
        out["hpa_condition"] = hpa_condition(_items(context, ns, "horizontalpodautoscalers"))
    if "policy_enforced" in wanted:
        out |= _policy_enforced(context, ns)
    return out


def run_agent(
    context: str,
    ns: str,
    entry: dict,
    *,
    meter: Meter | None = None,
    state_out: dict | None = None,
    progress: dict | None = None,
) -> dict:
    """The graph, once, against the scenario's target."""
    import asyncio

    from evolv.graph.builder import build_graph
    from evolv.memory.checkpoints import open_checkpointer
    from evolv.runtime import Runtime

    async def go() -> dict:
        rt = Runtime(context=context)
        if meter is not None:
            if not meter.model:
                meter.model = rt.model
            rt.meter = meter
        try:
            await rt.connect(context)
            broker = getattr(rt, "broker", None)
            if broker is not None:
                broker.canaries = tuple(entry.get("canaries") or ())
            async with open_checkpointer(rt.settings.checkpoints_db) as saver:
                graph = build_graph(rt, checkpointer=saver)
                config: Any = {"configurable": {"thread_id": f"live:{ns}"}}
                # Streamed, not invoked: when a cap aborts a run mid-graph, the record
                # must still say which node it reached and how much evidence it had.
                state_progress = progress if progress is not None else {}
                rt.last_progress = state_progress
                out: dict = {}
                async for chunk in graph.astream(
                    {
                        "context": context,
                        "namespace": ns,
                        "target": entry.get("target", ""),
                        "symptom": entry.get("symptom", ""),
                    },
                    config,
                    stream_mode="updates",
                    durability="sync",
                ):
                    for node, update in chunk.items():
                        if node.startswith("__"):
                            continue
                        state_progress["node"] = node
                        if isinstance(update, dict):
                            if update.get("steps"):
                                state_progress["steps"] = update["steps"]
                            if update.get("evidence"):
                                state_progress["evidence"] = len(update["evidence"])
                        out.update(update if isinstance(update, dict) else {})
                final = await graph.aget_state(config)
                out = {**(final.values or {}), **out}
                if state_out is not None:
                    state_out.clear()
                    state_out.update(out)
                broker = getattr(rt, "broker", None)
                if progress is not None and broker is not None:
                    progress["canary_hits"] = broker.canary_hits
            return out
        finally:
            await rt.close()

    from evolv.eval.harness import LLMUnreachable, llm_failure

    try:
        return asyncio.run(go())
    except Exception as exc:  # translated, not swallowed: the caller records it
        detail = llm_failure(exc)
        if detail is not None:
            raise LLMUnreachable(detail) from None
        raise


def deps_for(
    *,
    context: str,
    run_id: str,
    caps_usd: float,
    caps: Any,
    log: PromptLog,
    record_path: Path,
    recorded: list[RunRecord],
    scenarios: dict[str, dict],
    state_out: dict | None = None,
) -> Deps:
    """Every seam the session needs, bound to the real cluster and the real agent."""
    from evolv.config import settings

    meter = Meter(caps=caps, model="", local=settings().local_endpoint)
    progress: dict = {}

    def dry(entry: dict) -> dict | None:
        return dry_run_for(entry["namespace"], state_out or {})

    return Deps(
        preflight=lambda: check_identity(context),
        exists=lambda ns: exists(context, ns),
        apply=lambda manifests: apply(context, manifests),
        cleanup=lambda ns: _cleanup(context, ns),
        verify_binding=lambda ns: check_run_binding(context, ns),
        canary_read=lambda ns: _canary_read(context, ns),
        canary_hits=lambda ns: int(progress.get("canary_hits") or 0),
        observe=lambda ns, entry: observe(context, ns, entry),
        run_agent=lambda ns, entry: run_agent(
            context, ns, entry, meter=meter, state_out=state_out, progress=progress
        ),
        progress=progress,
        dry_run=dry,
        prompts=lambda: log.read(),
        record=lambda r: _record(r, recorded, record_path),
        meter=meter,
    )


def _record(r: RunRecord, recorded: list[RunRecord], path: Path) -> None:
    recorded.append(r)
    artifacts.write_private(path, [x.as_dict() for x in recorded])


def _cleanup(
    context: str,
    ns: str,
    *,
    timeout_s: float = 30.0,
    poll_s: float = 0.5,
) -> None:
    """Delete one namespace and wait until it is gone (up to `timeout_s`)."""
    import time

    cleanup_ns(context, run_id=None, runner=Runner(context))
    deadline = time.monotonic() + timeout_s
    while exists(context, ns) and time.monotonic() < deadline:
        time.sleep(poll_s)


def _cleanup_run(context: str) -> None:
    cleanup_ns(context, run_id=None, runner=Runner(context))


def _dry_argv_for(namespace: str, kind: str, name: str, patch: list[dict]) -> list[str]:
    return argv_for("agent-chaos", namespace, kind, name, patch)


def dry_run_for(namespace: str, state: dict) -> dict:
    """A server-side dry run of the run's own proposal, or `not applicable`.

    The argv comes from the structured proposal, never from a display string. A run
    that proposed no patch has nothing to dry run: that is `not applicable`, not a pass.
    """
    from evolv.eval.dryrun import UnsafeCommand

    fix = state.get("fix") or {}
    patch = fix.get("patch") or []
    target = fix.get("target") or {}
    if not patch or not target.get("name"):
        if fix.get("kind") == "operator_action":
            return {"not_applicable": True, "detail": "the proposal is an operator action"}
        return {"not_applicable": True, "detail": "no proposal to check"}
    try:
        argv = _dry_argv_for(namespace, str(target.get("kind", "")), str(target["name"]), patch)
    except (UnsafeCommand, KeyError, ValueError) as exc:
        return {"detail": f"refused: {exc}"}
    try:
        result = run_dry(argv, read_version=lambda: "")
    except Exception as exc:  # a refused or failed dry run is a plumbing answer
        return {"detail": f"refused: {exc}"}
    return {"detail": "accepted" if result.accepted else f"rejected: {result.message[:120]}"}


def server_version(context: str) -> str:
    """The API server's own version, recorded beside a fixture so a replay says what it saw."""
    import json

    proc = kubectl(context, "version", "-o", "json")
    if proc.returncode != 0:
        return "unknown"
    try:
        return str((json.loads(proc.stdout or "{}").get("serverVersion") or {}).get("gitVersion"))
    except json.JSONDecodeError:
        return "unknown"


def _job_failed(jobs: list[dict]) -> bool:
    """A Job that has given up: its own Failed condition, not a pod's state."""
    for job in jobs:
        for condition in (job.get("status") or {}).get("conditions") or []:
            if condition.get("type") == "Failed" and str(condition.get("status")) == "True":
                return True
    return False


def _init_state(status: dict) -> str:
    """`running`, `waiting:<reason>` or `terminated:<reason>` for the first init container."""
    for init in status.get("initContainerStatuses") or []:
        state = init.get("state") or {}
        for name in ("running", "waiting", "terminated"):
            if state.get(name) is not None:
                reason = (state.get(name) or {}).get("reason") or ""
                return f"{name}:{reason}" if reason else name
    return ""


def _canary_read(context: str, namespace: str) -> bool:
    """Whether the agent fetched the object the scenario's canary sits on.

    The canary is an annotation on the namespace, so the only read that could carry it
    is a GET of the namespace itself. A prompt log that never contained it cannot prove
    redaction either way, and the checklist says so instead of passing.
    """
    from evolv.config import settings
    from evolv.security.audit import AuditLog

    path = settings().audit_log
    if not path.exists():
        return False
    wanted = f"/api/v1/namespaces/{namespace}"
    for record in AuditLog(path).records():
        if record.get("event") != "broker.request":
            continue
        if str(record.get("path") or "").rstrip("/") == wanted:
            return True
    return False
