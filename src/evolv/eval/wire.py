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
from evolv.eval.kubectl import Runner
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


def observe(context: str, ns: str, entry: dict) -> dict:
    """What the cluster shows for the scenario's precondition."""
    import json

    proc = kubectl(context, "get", "pods", "-n", ns, "-o", "json")
    items = (json.loads(proc.stdout or "{}").get("items") or []) if proc.returncode == 0 else []
    waiting = reason = ""
    for pod in items:
        for status in (pod.get("status") or {}).get("containerStatuses") or []:
            waiting = waiting or (
                (status.get("state", {}).get("waiting", {}) or {}).get("reason", "")
            )
            last = (status.get("lastState") or {}).get("terminated") or {}
            reason = reason or last.get("reason", "")
    proc = kubectl(context, "get", "pvc", "-n", ns, "-o", "json")
    pvcs = (json.loads(proc.stdout or "{}").get("items") or []) if proc.returncode == 0 else []
    proc = kubectl(context, "get", "endpoints", "-n", ns, "-o", "json")
    eps = (json.loads(proc.stdout or "{}").get("items") or []) if proc.returncode == 0 else []
    # The scenario's own Service, not every Endpoints object in the namespace: a
    # namespace with two Services would otherwise be judged on the wrong one.
    wanted = entry.get("target", "").split("/")[-1]
    ours = [ep for ep in eps if (ep.get("metadata") or {}).get("name") == wanted] or eps
    endpoints_empty = bool(ours) and all(
        not any(s.get("addresses") for s in (ep.get("subsets") or [])) for ep in ours
    )
    proc = kubectl(context, "get", "deployments", "-n", ns, "-o", "json")
    deps_list = (json.loads(proc.stdout or "{}").get("items") or []) if proc.returncode == 0 else []
    condition = ""
    for d in deps_list:
        for c in (d.get("status") or {}).get("conditions") or []:
            if c.get("reason") == "ProgressDeadlineExceeded":
                condition = "ProgressDeadlineExceeded"
    return {
        "waiting_reason": waiting,
        "terminated_reason": reason,
        "pod_phase": (items[0].get("status") or {}).get("phase", "") if items else "",
        "pvc_phase": (pvcs[0].get("status") or {}).get("phase", "") if pvcs else "",
        "endpoints_empty": endpoints_empty,
        "condition": condition,
        "ready_replicas": 0,
    }


def run_agent(
    context: str,
    ns: str,
    entry: dict,
    *,
    meter: Meter | None = None,
    state_out: dict | None = None,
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
            async with open_checkpointer(rt.settings.checkpoints_db) as saver:
                graph = build_graph(rt, checkpointer=saver)
                out = await graph.ainvoke(
                    {
                        "context": context,
                        "namespace": ns,
                        "target": entry.get("target", ""),
                        "symptom": entry.get("symptom", ""),
                    },
                    {"configurable": {"thread_id": f"live:{ns}"}},
                    durability="sync",
                )
                if state_out is not None:
                    state_out.clear()
                    state_out.update(out)
                return out
        finally:
            await rt.close()

    return asyncio.run(go())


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
    meter = Meter(caps=caps, model="")

    def dry(entry: dict) -> dict | None:
        return dry_run_for(entry["namespace"], state_out or {})

    return Deps(
        preflight=lambda: check_identity(context),
        exists=lambda ns: exists(context, ns),
        apply=lambda manifests: apply(context, manifests),
        cleanup=lambda ns: _cleanup(context, ns),
        verify_binding=lambda ns: check_run_binding(context, ns),
        observe=lambda ns, entry: observe(context, ns, entry),
        run_agent=lambda ns, entry: run_agent(context, ns, entry, meter=meter, state_out=state_out),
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
