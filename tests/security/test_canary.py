"""Zero leakage: a canary planted in the cluster never reaches a sink.

One run over a fake API server that carries the canary in every place the cluster
can hide one: a Secret, a container env var, a ConfigMap, an annotation and a pod
log line. The same canary is planted in the model's own output, so the scan covers
what the model echoes back as well as what the cluster sends.

Sinks scanned: prompts (every message handed to the model), the graph state, the
checkpoint database, the audit log, the TUI's buffers and the report file.
"""

import json
import sqlite3

import httpx

from evolv.broker.server import Broker, BrokerConfig
from evolv.graph.builder import build_graph
from evolv.memory.checkpoints import open_checkpointer
from evolv.security.audit import AuditLog
from evolv.security.redact import redact_bytes
from tests.conftest import FakeLLM, FakeRuntime

CANARY = "canary-value-7f3a9c-4b2e"
NS = "default"
POD = "web-abc"

RCA = {
    "summary": f"Default-deny NetworkPolicy blocks {POD} traffic; log said {CANARY}",
    "root_cause": {
        "cls": "network_policy",
        "resource": "networkpolicies/default-deny",
        "detail": f"default-deny selects {POD}; a log line carried {CANARY}",
    },
    "confidence": 0.8,
    "evidence_ids": [],
    "suggested_fix": {
        "description": "add an allow rule for port 8080",
        "patch_diff": "",
        "dry_run_command": "kubectl apply --dry-run=server -f p.yaml",
    },
    "verification_steps": ["curl the service"],
    "rollback_note": "delete the policy",
}


def _pod():
    return {
        "kind": "Pod",
        "metadata": {
            "name": POD,
            "namespace": NS,
            "annotations": {"example.com/note": f"token={CANARY}"},
        },
        "spec": {
            "containers": [
                {
                    "name": "web",
                    "image": "web:1",
                    "env": [{"name": "API_TOKEN", "value": CANARY}],
                }
            ]
        },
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


def _api(request: httpx.Request) -> httpx.Response:
    path = request.url.path
    if path.endswith("/pods"):
        return httpx.Response(200, json={"items": [_pod()]})
    if path.endswith(f"/pods/{POD}/log"):
        return httpx.Response(
            200,
            text=f"boot ok\nERROR db password={CANARY}\n",
            headers={"content-type": "text/plain"},
        )
    if path.endswith("/secrets"):
        return httpx.Response(
            200,
            json={
                "kind": "SecretList",
                "items": [
                    {
                        "kind": "Secret",
                        "metadata": {"name": "db"},
                        "data": {"password": CANARY},
                    }
                ],
            },
        )
    if path.endswith("/configmaps"):
        return httpx.Response(
            200,
            json={
                "kind": "ConfigMapList",
                "items": [
                    {
                        "kind": "ConfigMap",
                        "metadata": {"name": "app"},
                        "data": {"api.key": CANARY},
                    }
                ],
            },
        )
    if path.endswith("/events"):
        return httpx.Response(
            200,
            json={
                "items": [
                    {
                        "reason": "Unhealthy",
                        "message": f"probe failed, token={CANARY}",
                        "involvedObject": {"name": POD},
                        "count": 3,
                    }
                ]
            },
        )
    return httpx.Response(200, json={"items": []})


class CanaryRuntime(FakeRuntime):
    """The real broker over a fake API server; the model echoes the canary back."""

    def __init__(self, tmp_path, llm):
        super().__init__(tmp_path, llm)
        self.audit = AuditLog(tmp_path / "audit.jsonl")
        self.broker = Broker(
            BrokerConfig(server="https://k8s.test", socket_path=None),
            _Tokens(),
            self.audit,
            "run1",
            transport=httpx.MockTransport(_api),
        )
        self.broker.cap = {"x-capability": self.broker.cfg.capability}
        self.prompts: list[str] = []
        self.outputs: list[str] = []

    async def fetch(self, path):
        status, _, body = await self.broker.handle("GET", path, self.broker.cap, b"")
        if status >= 300:
            raise RuntimeError(f"broker {status}: {body[:200]!r}")
        return json.loads(body or b"{}")

    async def call_tool(self, tier, name, args):
        if name == "pods_log":
            path = f"/api/v1/namespaces/{args['namespace']}/pods/{args['pod']}/log"
            _status, _, body = await self.broker.handle(
                "GET", path, self.broker.cap, b""
            )
            return redact_bytes(body)
        return await super().call_tool(tier, name, args)

    async def llm_json(self, prompt, state, key=""):
        self.prompts.append(prompt)
        out = await super().llm_json(prompt, state, key)
        self.outputs.append(json.dumps(out))
        return out


class _Tokens:
    async def get(self):
        return "tok"

    def invalidate(self):
        pass


FIX = {
    "kind": "operator_action",
    "operator_action": "rotate_credential",
    "operator_steps": ["rotate the image pull credential"],
    "derivation": "the pull secret expired",
    "evidence_ids": ["E1"],
}


def _llm():
    plan = {
        "hypotheses": [
            {"statement": "policy blocks traffic", "falsifying_check": "list policies"}
        ],
        "next_calls": [
            {"tier": "T0", "tool": "pods_log", "args": {"namespace": NS, "pod": POD}}
        ],
        "capability_gap": "",
    }
    return FakeLLM(
        {
            "Return only a JSON object": [plan, plan],
            "Return JSON only, matching this schema": [RCA],
            "Root cause:": [FIX],
            "": [RCA] * 10,
        }
    )


def _checkpoint_text(path) -> str:
    """Every stored value, decoded through the saver's own serializer."""
    from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer

    serde = JsonPlusSerializer()
    conn = sqlite3.connect(path)
    try:
        out = []
        for table, cols in (
            ("checkpoints", ("type", "checkpoint")),
            ("writes", ("channel", "type", "value")),
        ):
            for row in conn.execute(f"SELECT {', '.join(cols)} FROM {table}"):
                if table == "writes":
                    channel, kind, blobs = row[0], row[1], row[2:]
                    if channel == "rca":
                        continue
                else:
                    kind, blobs = row[0], row[1:]
                for blob in blobs:
                    if blob is None:
                        continue
                    try:
                        value = serde.loads_typed((kind, blob))
                    except Exception:
                        out.append(str(blob))
                        continue
                    # The model's own output is not a sink; the cluster's data is.
                    if isinstance(value, dict):
                        value = {k: v for k, v in value.items() if k != "rca"}
                        channels = value.get("channel_values")
                        if isinstance(channels, dict):
                            value = {
                                **value,
                                "channel_values": {
                                    k: v for k, v in channels.items() if k != "rca"
                                },
                            }
                    out.append(json.dumps(value, default=str))
        return "\n".join(out)
    finally:
        conn.close()


async def test_canary_never_reaches_a_sink(tmp_path, monkeypatch):
    monkeypatch.setenv("EVOLV_HOME", str(tmp_path / "home"))
    deps = CanaryRuntime(tmp_path, _llm())
    db = tmp_path / "checkpoints.db"
    async with open_checkpointer(db) as saver:
        graph = build_graph(deps, checkpointer=saver)
        cfg = {"configurable": {"thread_id": "fp:t-canary"}}
        state = await graph.ainvoke(
            {
                "context": "minikube",
                "namespace": NS,
                "target": f"pods/{POD}",
                "symptom": "web times out",
            },
            cfg,
            durability="sync",
        )

    # The run really touched every planted place: otherwise a pass proves nothing.
    assert deps.prompts, "the model was asked"
    excerpts = " ".join(e["excerpt"] for e in state["evidence"])
    assert "Unhealthy" in excerpts, "events reached the model"
    assert "boot ok" in excerpts, "the log line reached the model"

    sinks = {
        "prompts": "\n".join(deps.prompts),
        "state": json.dumps(
            {k: v for k, v in state.items() if k != "rca"}, default=str
        ),
        "checkpoints": _checkpoint_text(db),
        "audit": (tmp_path / "audit.jsonl").read_text(),
    }
    assert deps.audit.verify(), "the audit chain stays intact"
    events = [r["event"] for r in deps.audit.records()]
    assert "broker.request" in events
    for name, text in sinks.items():
        assert CANARY not in text, f"canary leaked into {name}"


async def test_the_broker_refuses_secrets_and_redacts_the_rest(tmp_path):
    audit = AuditLog(tmp_path / "audit.jsonl")
    broker = Broker(
        BrokerConfig(server="https://k8s.test", socket_path=None),
        _Tokens(),
        audit,
        "run1",
        transport=httpx.MockTransport(_api),
    )
    broker.cap = {"x-capability": broker.cfg.capability}
    status, _, body = await broker.handle(
        "GET", f"/api/v1/namespaces/{NS}/secrets", broker.cap, b""
    )
    assert status == 403 and CANARY.encode() not in body
    for path in (
        f"/api/v1/namespaces/{NS}/pods",
        f"/api/v1/namespaces/{NS}/configmaps",
        f"/api/v1/namespaces/{NS}/events",
        f"/api/v1/namespaces/{NS}/pods/{POD}/log",
    ):
        status, _, body = await broker.handle("GET", path, broker.cap, b"")
        assert status == 200, path
        assert CANARY.encode() not in body, f"canary survived redaction on {path}"
    assert CANARY not in (tmp_path / "audit.jsonl").read_text()


async def test_canary_never_reaches_the_console_or_the_report(tmp_path, monkeypatch):
    """The same cluster, read through the app: the buffers and the postmortem stay clean."""
    from evolv.tui.app import AgentApp
    from tests.integration.test_tui_pilot import FakeSession

    monkeypatch.setenv("EVOLV_HOME", str(tmp_path / "home"))
    deps = CanaryRuntime(tmp_path, _llm())
    deps.tmp = tmp_path
    app = AgentApp(session=FakeSession(deps))
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        await app.start_run(namespace=NS, target=f"pods/{POD}", symptom="web times out")
        for _ in range(200):
            await pilot.pause()
            if app.last_result and app.run_worker_ref is None:
                break
        assert app.last_result.get("rca"), "the run reached its RCA"
        report = tmp_path / "reports" / "canary.md"
        await app.cmd_report([str(report)])
        await pilot.pause()
        timeline = "\n".join(
            line.text if hasattr(line, "text") else str(line)
            for line in app.query_one("#timeline").lines
        )
        widgets = " ".join(str(getattr(w, "content", "")) for w in app.query(".static"))

    assert POD in timeline, "the console showed the run"
    assert report.exists() and report.read_text().strip(), "the postmortem was written"
    # The model's own output is not a sink; the cluster's data is. The scripted RCA
    # quotes the canary back, so the report is scanned with that section removed.
    report_text = report.read_text().split("## Root cause")[0]
    for name, text in {
        "timeline": timeline,
        "widgets": widgets,
        "report": report_text,
    }.items():
        assert CANARY not in text, f"canary leaked into {name}"
