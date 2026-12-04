import httpx
import pytest

from evolv.broker.allowlist import Denied, check, check_tool_scope
from evolv.broker.server import Broker, BrokerConfig
from evolv.security.audit import AuditLog

CANARY = "canary-value-7f3a9c"


class FakeTokens:
    def __init__(self):
        self.invalidated = 0

    async def get(self):
        return "tok"

    def invalidate(self):
        self.invalidated += 1


@pytest.mark.parametrize(
    "path",
    [
        "/api/v1/secrets",
        "/api/v1/namespaces/x/secrets",
        "/api/v1/namespaces/x/pods/exec",
        "/api/v1/namespaces/x/pods/p/exec",
        "/api/v1/namespaces/x/pods/p/portforward",
        "/api/v1/namespaces/x/serviceaccounts/sa/token",
        "/apis/rbac.authorization.k8s.io/v1/clusterroles",
        "/api/v1/nodes/n/proxy",
    ],
)
def test_denied_paths(path):
    with pytest.raises(Denied):
        check(path)


@pytest.mark.parametrize(
    "path",
    [
        "/api/v1/namespaces/x/pods",
        "/api/v1/namespaces/x/pods/p/log",
        "/apis/apps/v1/namespaces/x/deployments",
        "/apis/networking.k8s.io/v1/namespaces/x/networkpolicies",
    ],
)
def test_allowed_paths(path):
    check(path)


def test_configmaps_can_be_disabled():
    with pytest.raises(Denied):
        check("/api/v1/namespaces/x/configmaps", read_configmaps=False)


def test_extra_group_opt_in():
    p = "/apis/example.com/v1/things"
    with pytest.raises(Denied):
        check(p)
    check(p, extra_groups=("example.com",))


def test_tool_scope():
    check_tool_scope(
        "/apis/networking.k8s.io/v1/namespaces/a/networkpolicies",
        ["GET /apis/networking.k8s.io/v1/namespaces/a/networkpolicies"],
    )
    with pytest.raises(Denied):
        check_tool_scope("/api/v1/namespaces/a/pods", ["GET /api/v1/namespaces/a/services"])


@pytest.fixture()
def broker(tmp_path):
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/pods"):
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "kind": "Pod",
                            "metadata": {"name": "p"},
                            "spec": {
                                "containers": [{"env": [{"name": "API_TOKEN", "value": CANARY}]}]
                            },
                        }
                    ]
                },
            )
        return httpx.Response(200, json={"ok": True})

    cfg = BrokerConfig(server="https://k8s.test", socket_path=None)
    b = Broker(
        cfg,
        FakeTokens(),
        AuditLog(tmp_path / "audit.jsonl"),
        "run1",
        transport=httpx.MockTransport(handler),
    )
    b.cap = {"x-capability": cfg.capability}
    return b


async def test_broker_rejects_non_get(broker):
    status, _, _ = await broker.handle("POST", "/api/v1/namespaces/x/pods", {}, b"{}")
    assert status == 405


async def test_broker_rejects_secrets(broker):
    status, _, body = await broker.handle("GET", "/api/v1/secrets", broker.cap, b"")
    assert status == 403 and b"denied" in body


async def test_broker_rejects_bad_capability(broker):
    status, _, body = await broker.handle("GET", "/api/v1/pods", {"x-capability": "nope"}, b"")
    assert status == 403 and b"capability" in body


def test_pods_exec_name_slot_denied():
    with pytest.raises(Denied):
        check("/api/v1/namespaces/x/pods/exec")


async def test_broker_redacts_and_audits(broker):
    status, _, body = await broker.handle("GET", "/api/v1/namespaces/x/pods", broker.cap, b"")
    assert status == 200
    assert CANARY.encode() not in body
    events = [r["event"] for r in broker.audit.records()]
    assert "broker.request" in events and broker.audit.verify()


async def test_broker_tool_scope_enforced(broker):
    broker.register_tool("t", ["GET /api/v1/namespaces/x/services"])
    status, _, _ = await broker.handle(
        "GET", "/api/v1/namespaces/x/pods", broker.cap, b"", tool="t"
    )
    assert status == 403
