import json

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from evolv.graph.evidence import evidence_id
from evolv.graph.meter import Meter
from evolv.memory.runbooks import SqliteRunbookStore
from evolv.runtime import _extract_json
from evolv.sandbox.runner import SandboxResult
from evolv.security.audit import AuditLog
from evolv.tools.manifest import ToolRegistry

DEFAULT = ""


@pytest.fixture(autouse=True)
def isolate_from_cluster(tmp_path, monkeypatch, request):
    """No unit test may touch the operator's kubeconfig or dial a real host.

    A developer's `~/.kube/config` points at `agent-lab` with admin credentials, and a
    test that forgets to stub a cluster call would otherwise reach it. CI has no
    kubeconfig, so CI passing is no protection. Tests that genuinely need a cluster
    carry the `live` marker and opt out.
    """
    if "live" in request.keywords:
        request.node._isolation_exempt = True
        yield
        return
    import os
    import socket

    cfg = tmp_path / "empty-kubeconfig"
    cfg.write_text("")
    # KUBECONFIG takes precedence in evolv.cluster.kubeconfig_path, so the real home
    # kubeconfig is never opened. HOME itself stays as-is: the sandbox escape tests
    # depend on the real home being outside the writable sandbox view.
    monkeypatch.setenv("KUBECONFIG", str(cfg))
    proxy_vars = {"http_proxy", "https_proxy", "all_proxy", "no_proxy"}
    for key in list(os.environ):
        if key.startswith("KUBERNETES_") or key.lower() in proxy_vars:
            monkeypatch.delenv(key, raising=False)

    _reset_settings()

    real_connect = socket.socket.connect
    loopback = {"127.0.0.1", "::1", "localhost"}

    def guarded_connect(self, address):
        if isinstance(address, tuple) and address and isinstance(address[0], str):
            host = address[0]
            if host not in loopback and not host.startswith("127."):
                raise AssertionError(f"non-loopback socket blocked in offline test: {host}")
        return real_connect(self, address)

    monkeypatch.setattr(socket.socket, "connect", guarded_connect)
    yield
    _reset_settings()


def _reset_settings() -> None:
    from evolv import config

    fn = getattr(config, "settings", None)
    if hasattr(fn, "cache_clear"):
        fn.cache_clear()


@pytest.fixture()
def agent_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setenv("EVOLV_HOME", str(home))
    from evolv import config

    config.reset_settings()
    yield home
    config.reset_settings()


class FakeLLM:
    """Replays responses, keyed by prompt text or by graph state.

    Prompt-text keys are a trap: any wording change in a prompt silently reroutes a
    scripted answer. Prefer `set_state`, keyed by what the node is and what the run
    has done so far, which only changes when the graph's behaviour changes.

    State key: "<node>@<step>#<evidence count>" plus a bare "<node>" fallback, and
    the "" key answers anything unclaimed.
    """

    def __init__(self, responses: dict[str, list[dict]] | None = None) -> None:
        self.responses: dict[str, list[dict]] = {}
        self.by_state: dict[str, list[dict]] = {}
        self.allow_fallback = False
        self.calls: list[str] = []
        if responses:
            self.set(responses)

    def set(self, responses: dict[str, list[dict]]) -> None:
        self.responses = {k: list(v) for k, v in responses.items()}

    def set_state(self, responses: dict[str, list[dict]], allow_fallback: bool = False) -> None:
        """Key answers by graph state. Unmatched keys fail unless fallback is opted into.

        A silent bare-node fallback can answer a state it was never meant for, which
        is how a test starts passing for the wrong reason.
        """
        self.by_state = {k: list(v) for k, v in responses.items()}
        self.responses = {}
        self.allow_fallback = allow_fallback

    @staticmethod
    def state_keys(node: str, state: dict) -> list[str]:
        step = state.get("steps", 0)
        evidence = len(state.get("evidence") or [])
        return [f"{node}@{step}#{evidence}", node]

    async def by_graph_state(self, node: str, state: dict):
        self.calls.append(f"state:{node}")
        exact, bare = self.state_keys(node, state)
        for key in [exact] + ([bare] if self.allow_fallback else []):
            if self.by_state.get(key):
                return _Msg(_as_json(self.by_state[key].pop(0)))
        if self.responses.get(DEFAULT):
            return _Msg(_as_json(self.responses[DEFAULT].pop(0)))
        hint = "" if self.allow_fallback else " (bare-node fallback is off)"
        raise AssertionError(
            f"no scripted response for state {exact}{hint}; scripted: {sorted(self.by_state)}"
        )

    async def ainvoke(self, messages):
        prompt = messages[-1].content
        self.calls.append(prompt)
        for key in sorted((k for k in self.responses if k and k in prompt), key=len, reverse=True):
            if self.responses[key]:
                return _Msg(_as_json(self.responses[key].pop(0)))
        if self.responses.get(DEFAULT):
            return _Msg(_as_json(self.responses[DEFAULT].pop(0)))
        raise AssertionError(f"no scripted response for prompt: {prompt[:200]}")


def _as_json(item):
    """A dict is serialized; a callable is asked for one at replay time."""
    if callable(item):
        item = item()
    return item if isinstance(item, str) else json.dumps(item)


class _Msg:
    def __init__(self, content: str) -> None:
        self.content = content


@pytest.fixture()
def fake_llm():
    return FakeLLM


# ---- a whole fake cluster, shared by the graph and TUI tests ----------------

SCRIPT_EID = evidence_id("script:list_network_policies", {"stdout": '[{"name": "default-deny"}]'})

NETPOL_SCRIPT = """\
import json
import k8s_ro
items = k8s_ro.list("/apis/networking.k8s.io/v1/namespaces/%s/networkpolicies" % NS)
print(json.dumps([{"name": i["metadata"]["name"]} for i in items.get("items", [])]))
"""

RCA = {
    "summary": "Default-deny NetworkPolicy blocks web-abc traffic",
    "root_cause": {
        "cls": "network_policy",
        "resource": "networkpolicies/default-deny",
        "detail": "default-deny selects web-abc and has no allow rule",
    },
    "confidence": 0.86,
    "evidence_ids": ["{script_eid}"],
    "suggested_fix": {"description": "add an allow rule for port 8080"},
    "verification_steps": ["curl the service"],
    "rollback_note": "delete the policy",
}


def conclusive_rca(**overrides) -> dict:
    """The RCA a test needs when it asserts `conclusive`.

    The shared `RCA` is deliberately not actionable, so the actionability gate stays
    visible instead of being satisfied by every fixture. A test that wants a
    conclusion opts in here, with an enumerated operator action and its target.
    """
    rca = {
        **RCA,
        "suggested_fix": {
            "description": "add an allow rule for port 8080",
            "operator_action": "fix_upstream_source",
            "operator_steps": ["add a NetworkPolicy allowing ingress to web on 8080"],
        },
    }
    rca.update(overrides)
    return rca


FIX_RESPONSE = {
    "kind": "operator_action",
    "operator_action": "fix_upstream_source",
    "operator_steps": ["add a NetworkPolicy allowing ingress to web on 8080"],
    "derivation": "default-deny selects every pod in the namespace [E1]",
    "evidence_ids": ["E1"],
}


SCRIPT_RESPONSE = {
    "name": "list_network_policies",
    "description": "List NetworkPolicies in a namespace",
    "params": {"namespace": {"type": "string", "required": True}},
    "api_calls": ["GET /apis/networking.k8s.io/v1/namespaces/{ns}/networkpolicies"],
    "code": NETPOL_SCRIPT,
}


def plan_with_gap():
    return {
        "hypotheses": [
            {
                "statement": "network policy blocks traffic",
                "falsifying_check": "list policies in the namespace",
            }
        ],
        "next_calls": [{"tier": "T0", "tool": "pods_list", "args": {"namespace": "default"}}],
        "capability_gap": "NetworkPolicy objects and their selectors",
    }


def promotion_llm():
    """A model script that drives one run to the promotion interrupt."""
    return FakeLLM(
        {
            'Return only a JSON object:\n{"hypotheses"': [plan_with_gap()],
            "Write a single Python script": [SCRIPT_RESPONSE],
            "Return JSON only, matching this schema": [conclusive_rca()],
            "Root cause:": [FIX_RESPONSE],
            "": [conclusive_rca()] * 10,
        }
    )


class FakeRuntime:
    """Stands in for Runtime: no cluster, no network, scripted model."""

    def __init__(self, tmp_path, llm):
        self.context = "minikube"
        self.run_id = "run1"
        self.approver = "alice"
        self.model = "fake-model"
        self.max_tool_calls = 40
        self.llm = llm
        self.registry = ToolRegistry(tmp_path / "tools")
        self.runbooks = SqliteRunbookStore(tmp_path / "runbooks.db")
        self.audit = AuditLog(tmp_path / "audit.jsonl")
        self.meter = Meter(run_id=self.run_id)
        self.broker = _Broker()
        self.checkpointer = InMemorySaver()
        self.promoted_calls = []
        self.t0_calls = []
        self.sandbox_calls = 0

        class _Policy:
            def for_context(self, _):
                from evolv.policy import ClusterPolicy

                return ClusterPolicy(
                    tier="local",
                    llm_egress="allow",
                    max_steps=12,
                    max_tokens=150000,
                    wall_clock_s=600,
                )

        self.policy = _Policy()

    async def connect(self, context):
        self.context = context

    async def close(self):
        self.runbooks.close()

    async def fingerprint(self, context):
        return "fp-minikube"

    async def fetch(self, path):
        # A collection path answers with items; a single-object path answers with that
        # object, as the API server does.
        segments = [s for s in path.split("/") if s]
        if len(segments) >= 2 and segments[-2] in (
            "pods",
            "networkpolicies",
            "services",
            "deployments",
            "statefulsets",
            "daemonsets",
            "configmaps",
        ):
            kind = {
                "pods": "Pod",
                "networkpolicies": "NetworkPolicy",
                "services": "Service",
                "deployments": "Deployment",
                "statefulsets": "StatefulSet",
                "daemonsets": "DaemonSet",
                "configmaps": "ConfigMap",
            }[segments[-2]]
            return {
                "kind": kind,
                "apiVersion": "v1",
                "metadata": {
                    "name": segments[-1],
                    "namespace": "default",
                    "resourceVersion": "48213",
                },
                "spec": {
                    "template": {
                        "spec": {
                            "containers": [
                                {
                                    "name": "web",
                                    "resources": {"limits": {"memory": "32Mi"}},
                                }
                            ]
                        }
                    }
                },
            }
        return {
            "items": [
                {
                    "kind": "Pod",
                    "metadata": {"name": "web-abc", "namespace": "default"},
                    "status": {
                        "phase": "Running",
                        "containerStatuses": [
                            {
                                "name": "web",
                                "ready": True,
                                "restartCount": 0,
                                "state": {"running": {}},
                            }
                        ],
                    },
                }
            ]
        }

    async def catalog(self):
        return {
            "t0": [{"name": "pods_list", "description": "list pods"}],
            "t1": self.registry.catalog(),
        }

    async def call_tool(self, tier, name, args):
        if tier == "T1":
            self.promoted_calls.append((name, args))
            self.meter.sandbox(name, 0)  # a promoted tool is a sandbox run
            self.audit.write("broker.request", run_id=self.run_id, path="/apis/netpol", tool=name)
            result = {
                "exit_code": 0,
                "stdout": '[{"name": "default-deny"}]',
                "stderr": "",
                "items": [
                    {
                        "kind": "NetworkPolicy",
                        "metadata": {"name": "default-deny", "namespace": "default"},
                    }
                ],
            }
            self.t1_evidence = evidence_id(f"{name}:{args}", result)
            return result
        self.t0_calls.append((name, args))
        self.meter.tool(name)
        self.audit.write("broker.request", run_id=self.run_id, path=f"/api/v1/{name}", tool="")
        return {
            "items": [
                {
                    "kind": "Pod",
                    "metadata": {"name": "web-abc", "namespace": "default"},
                    "status": {"phase": "Running"},
                }
            ]
        }

    def windows_for(self, context=None):
        from evolv.scanner.classify import DEFAULT_WINDOWS

        return DEFAULT_WINDOWS

    def script_paths(self):
        return ["/apis/networking.k8s.io/v1/namespaces/default/networkpolicies/default-deny"]

    async def run_sandbox(self, code):
        self.sandbox_calls += 1
        self.meter.sandbox("sandbox", 0)  # the real runtime meters every sandbox run
        self.audit.write("broker.request", run_id=self.run_id, path="/apis/netpol", tool="sandbox")
        return SandboxResult(
            exit_code=0,
            stdout='[{"name": "default-deny"}]',
            stderr="",
            isolation="bwrap",
        )

    async def run_gates_runner(self, spec, workdir):
        return SandboxResult(exit_code=0, stdout="ok", stderr="")

    async def llm_json(self, prompt, state, key=""):
        budget = dict(state.get("budget") or {})
        budget["tokens"] = budget.get("tokens", 0) + 100
        state["budget"] = budget
        if getattr(self.llm, "by_state", None):
            msg = await self.llm.by_graph_state(key or "unknown", state)
        else:
            msg = await self.llm.ainvoke([type("M", (), {"content": prompt})()])
        self.meter.llm([prompt], msg)
        out = _extract_json(msg.content)
        # Evidence ids are sequential per run, so a scripted citation names a
        # placeholder that resolves against the ledger this state actually holds.
        ledger = list(state.get("evidence") or [])
        out["evidence_ids"] = [
            i.format(script_eid=SCRIPT_EID) if isinstance(i, str) else i
            for i in out.get("evidence_ids") or []
        ]
        by_sha = {e.get("sha"): e["id"] for e in ledger}
        out["evidence_ids"] = [by_sha.get(i, i) for i in out["evidence_ids"]]
        return out

    def record_runbook(self, cluster_fp, state):
        from evolv.memory.runbooks import Runbook

        rca = state.get("rca") or {}
        if rca.get("status") != "conclusive" or not state.get("signature"):
            return None
        return self.runbooks.upsert(
            Runbook(
                cluster_fp=cluster_fp,
                signature=state["signature"],
                symptom=state.get("symptom", ""),
                root_cause_class=(rca.get("root_cause") or {}).get("cls", ""),
                evidence_summary=(rca.get("summary") or "")[:2000],
            )
        )


class _Broker:
    def register_tool(self, name, calls):
        pass
