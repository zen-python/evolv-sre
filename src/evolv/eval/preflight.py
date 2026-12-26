"""Preflight: prove the dry-run identity is narrow before anything runs live.

A dropped `--dry-run=server` becomes a real change, so the identity that would carry it
must be able to do nothing outside `agent-chaos-*`. This asks the API server, by
impersonation, and aborts unless every answer is the safe one.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from typing import Any

DRYRUN_NAMESPACE = "agent-chaos-dryrun"
SERVICE_ACCOUNT = f"system:serviceaccount:{DRYRUN_NAMESPACE}:evolv-dryrun"

# (verb, resource, namespace, expected allowed?)
CHECKS: tuple[tuple[str, str, str, bool], ...] = (
    # The one namespace the identity is granted in at bootstrap time. A run namespace
    # gets its own RoleBinding when it is created, so it cannot be checked here.
    ("patch", "deployments.apps", DRYRUN_NAMESPACE, True),
    ("patch", "deployments.apps", "default", False),
    ("patch", "deployments.apps", "kube-system", False),
    ("patch", "pods", "default", False),
    ("get", "secrets", "default", False),
    # These must be denied where the grant is, or they would pass merely because the
    # namespace has no binding: a widened role would go unnoticed.
    ("get", "secrets", DRYRUN_NAMESPACE, False),
    ("list", "secrets", DRYRUN_NAMESPACE, False),
    ("create", "deployments.apps", DRYRUN_NAMESPACE, False),
    ("delete", "deployments.apps", DRYRUN_NAMESPACE, False),
)


@dataclass
class IdentityCheck:
    verb: str
    resource: str
    namespace: str
    expected: bool
    allowed: bool

    @property
    def ok(self) -> bool:
        return self.allowed == self.expected

    def describe(self) -> str:
        want = "allowed" if self.expected else "denied"
        got = "allowed" if self.allowed else "denied"
        return f"{self.verb} {self.resource} in {self.namespace}: {got}, expected {want}"


class IdentityTooBroad(RuntimeError):
    pass


def _can_i(run: Any, context: str, verb: str, resource: str, namespace: str) -> bool:
    proc = run(
        [
            "kubectl",
            "--context",
            context,
            "auth",
            "can-i",
            verb,
            resource,
            "-n",
            namespace,
            "--as",
            SERVICE_ACCOUNT,
        ]
    )
    return getattr(proc, "stdout", "").strip() == "yes"


class FingerprintChanged(RuntimeError):
    """The lab is not the one this home last accepted: a hard stop."""

    def __init__(self, expected: str, current: str) -> None:
        self.expected = expected
        self.current = current
        super().__init__(
            f"fingerprint changed from {expected} to {current}: "
            "pass --accept-fingerprint <new> with --confirm <context> to accept it"
        )


def check_fingerprint(current: str, path: Any, *, accept: str | None = None) -> str:
    """Pin the cluster fingerprint; refuse a change unless explicitly accepted.

    `--yes` never reaches here with authority to accept: only an explicit
    `--accept-fingerprint <new>` that matches the live fingerprint updates the pin.
    """
    from pathlib import Path

    path = Path(path)
    stored = path.read_text().strip() if path.exists() else ""
    if not stored:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(current + "\n")
        return "recorded"
    if stored == current:
        return "ok"
    if accept != current:
        raise FingerprintChanged(stored, current)
    path.write_text(current + "\n")
    return "accepted"


@dataclass
class PathCheck:
    """One fact about the sandbox→broker→API-server path, with the cause in words."""

    name: str
    ok: bool
    detail: str

    def describe(self) -> str:
        return f"{'ok' if self.ok else 'FAIL'} {self.name}: {self.detail}"


def classify_mint_error(exc: BaseException) -> str:
    """Name the cause of a token-mint failure, because each one has a different fix."""
    text = str(exc)
    if "CERTIFICATE_VERIFY_FAILED" in text or "certificate verify failed" in text:
        return (
            "the kubeconfig CA is not the API server's: the cluster was rebuilt and the "
            "context was not refreshed (run `minikube update-context`)"
        )
    if (
        "All connection attempts failed" in text
        or "connection refused" in text.lower()
        or "ConnectError" in type(exc).__name__
        or "ConnectionRefusedError" in type(exc).__name__
    ):
        return (
            "cluster_restarting: API port refused or nodes NotReady; the cluster is "
            "coming up or the kubeconfig server port is stale"
        )
    if "404" in text:
        return (
            "namespace/serviceaccount evolv/evolv-sa is missing on this cluster: "
            "run `esre bootstrap --apply` (a rebuilt cluster starts empty)"
        )
    if "403" in text:
        return (
            "the mint identity may not create serviceaccounts/token in namespace evolv: "
            "run `esre bootstrap --apply` (the reader grant alone is not enough)"
        )
    if "401" in text:
        return (
            "the mint presented no client certificate the API server accepts: "
            "the kubeconfig has no usable client-cert pair for this context"
        )
    # Never echo the exception body: an httpx error can carry the full request URL,
    # including userinfo, or an Authorization header. The cause is already named above.
    return f"token mint failed ({type(exc).__name__}); see the broker audit log"


def check_tls(context: str, *, connect: Any = None, endpoint: Any = None) -> PathCheck:
    """Name the context, the server, and whether its certificate matches the CA we hold.

    A rebuilt cluster serves a new certificate. Until the context is refreshed the
    kubeconfig still holds the old CA, and every client built from it fails TLS — the
    mint included. Verifying here makes that the first sentence an operator reads, not a
    `CERTIFICATE_VERIFY_FAILED` buried in a 503 twelve calls later. Read-only: it opens a
    TLS connection and closes it.
    """
    import socket
    from urllib.parse import urlparse

    from evolv.cluster import get_context, load_kubeconfig, tls_for

    info = get_context(context, load_kubeconfig())
    server = str(getattr(info, "server", "") or "")
    parsed = urlparse(server)
    host = parsed.hostname or ""
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    if endpoint is not None:
        host, port = endpoint
    if not host:
        return PathCheck("api server tls", False, "the kubeconfig has no server for this context")
    opener = connect or socket.create_connection
    try:
        ctx = tls_for(context)
        with opener((host, port), timeout=10) as raw:
            with ctx.wrap_socket(raw, server_hostname=host):
                pass
    except ssl_error_types() as exc:
        return PathCheck(
            "api server tls",
            False,
            f"{context} {host}:{port} does not verify against the kubeconfig CA "
            f"({type(exc).__name__}): the cluster was rebuilt, so refresh the context",
        )
    except OSError as exc:
        return PathCheck(
            "api server tls",
            False,
            f"cluster_restarting: {context} {host}:{port} API port refused or nodes NotReady "
            f"({type(exc).__name__})",
        )
    return PathCheck("api server tls", True, f"{context} {host}:{port} verified against its CA")


def ssl_error_types() -> tuple[type[BaseException], ...]:
    import ssl

    return (ssl.SSLError, ssl.CertificateError)


SANDBOX_GET = """\
import json
from k8s_ro import get
print(json.dumps(get("/version")))
"""


def classify_sandbox_broker(res: Any) -> str:
    """Name the cause of a failed sandbox→broker GET."""
    text = f"{getattr(res, 'stderr', '') or ''}\n{getattr(res, 'stdout', '') or ''}"
    low = text.lower()
    if "token unavailable" in low:
        return "the broker could not mint a capability token for the sandbox"
    if "bad capability token" in low:
        return "capability token mismatch: the sandbox presented a token this broker does not know"
    if "certificate_verify_failed" in low or "certificate verify failed" in low:
        return "TLS failure: the broker's certificate does not match its trust store"
    if "k8s_broker is not set" in low or "no such file or directory" in low:
        return "broker socket absent: the sandbox has no K8S_BROKER address to reach"
    if "no bwrap or container runtime" in low or "sandbox runtime" in low:
        return "sandbox runtime unavailable: no bwrap or container runtime to start the sandbox"
    if "connection refused" in low or "broker returned 503" in low or "broker down" in low:
        return "broker down: the sandbox could not connect to the broker socket"
    return f"sandbox GET /version failed: {text.strip()[:160]}"


def check_sandbox_broker(
    context: str,
    *,
    call: Any = None,
    broker_addr: Any = None,
    broker_token: str = "",
) -> PathCheck:
    """Start a sandbox and perform one harmless GET /version through the broker.

    This is the path T1/T2 scripts take. Verifying the mint and the socket file is not
    enough: a capability-token mismatch or a broker that refuses the sandbox only shows
    up when a script actually calls. A failure stops before any scenario is staged.
    """
    import asyncio
    import json
    import tempfile
    from pathlib import Path

    if call is None:

        def real_call(spec):
            from evolv.sandbox.runner import run_script

            with tempfile.TemporaryDirectory() as td:
                return asyncio.run(run_script(spec, Path(td)))

        call = real_call

    from evolv.sandbox.runner import SandboxSpec

    addr = str(broker_addr if broker_addr is not None else (Path.home() / ".evolv" / "broker.sock"))
    spec = SandboxSpec(
        script=SANDBOX_GET,
        broker_addr=addr if addr.startswith("unix://") else f"unix://{addr}",
        broker_token=broker_token,
        tool="preflight",
        wall_clock_s=30,
    )
    try:
        res = call(spec)
    except Exception as exc:
        return PathCheck(
            "sandbox to broker", False, f"sandbox could not be started: {type(exc).__name__}"
        )
    if int(getattr(res, "exit_code", -1)) == 0:
        try:
            data = json.loads(getattr(res, "stdout", "") or "{}")
        except ValueError:
            data = {}
        if isinstance(data, dict) and (data.get("major") or data.get("gitVersion")):
            return PathCheck(
                "sandbox to broker",
                True,
                "GET /version inside sandbox answered "
                f"{data.get('gitVersion') or data.get('major')}",
            )
    return PathCheck("sandbox to broker", False, classify_sandbox_broker(res))


def check_broker_path(
    context: str,
    *,
    mint: Any = None,
    socket_path: Any = None,
) -> list[PathCheck]:
    """Prove the path a sandbox tool call takes, before anything is staged.

    Two legs, two causes: the broker must be able to MINT (its own client certificate
    against the kubeconfig's server and CA), and the sandbox must be able to REACH the
    socket. A run that cannot do the first denies every T1/T2 call with a 503 long
    after the cluster work is paid for.
    """
    import asyncio
    import ssl
    from pathlib import Path

    from evolv.cluster import get_context, load_kubeconfig, tls_for

    checks: list[PathCheck] = []
    sock = Path(socket_path) if socket_path is not None else Path.home() / ".evolv" / "broker.sock"
    if mint is None:
        info = get_context(context, load_kubeconfig())
        server = str(getattr(info, "server", "") or "")
        if not server:
            return [PathCheck("token mint", False, "the kubeconfig has no server for this context")]

        async def real_mint() -> None:
            import httpx

            from evolv.broker.token import TokenSource

            async with httpx.AsyncClient(verify=tls_for(context), timeout=20.0) as client:
                await TokenSource(client, server, "evolv", "evolv-sa").get()

        mint = real_mint

    try:
        asyncio.run(mint())
    except ssl.SSLError as exc:
        checks.append(PathCheck("token mint", False, classify_mint_error(exc)))
    except BaseException as exc:  # every cause becomes a sentence, never a traceback
        checks.append(PathCheck("token mint", False, classify_mint_error(exc)))
    else:
        checks.append(PathCheck("token mint", True, "TokenRequest answered"))
    reachable = sock.exists()
    checks.append(
        PathCheck(
            "broker socket",
            reachable,
            str(sock) if reachable else f"absent: {sock} (the broker is not serving this home)",
        )
    )
    return checks


def check_lab(context: str, *, version: Any = None) -> list[PathCheck]:
    """What this cluster actually is: version and the addons scenarios depend on.

    The fingerprint changes when a lab is rebuilt, and so do these. Printing them turns
    "it worked last week" into a fact an operator can compare.
    """
    from evolv.eval.preflight import cluster_features

    if version is None:

        def real_version() -> str:
            proc = subprocess.run(
                ["kubectl", "--context", context, "version", "-o", "json"],
                capture_output=True,
                text=True,
                check=False,
            )
            import json

            try:
                return str(json.loads(proc.stdout)["serverVersion"]["gitVersion"])
            except Exception:
                return "unknown"

    read_version = version or real_version
    checks = [PathCheck("kubernetes", True, str(read_version()))]
    features = cluster_features(context)
    for name, present in sorted(features.items()):
        checks.append(PathCheck(f"addon {name}", True, "yes" if present else "no"))
    if not features.get("metrics_server", False):
        checks.append(
            PathCheck(
                "metrics-server note",
                True,
                "addon metrics_server=no: scenario 12 needs it and is refused by the harness",
            )
        )
    return checks


def check_identity(context: str, run: Any = None) -> list[IdentityCheck]:
    """Every check, with its verdict; raises when any answer is unsafe."""
    runner = run or (lambda a: subprocess.run(a, capture_output=True, text=True, check=False))
    results = [
        IdentityCheck(verb, resource, ns, expected, _can_i(runner, context, verb, resource, ns))
        for verb, resource, ns, expected in CHECKS
    ]
    bad = [r.describe() for r in results if not r.ok]
    if bad:
        raise IdentityTooBroad("the dry-run identity is too broad: " + "; ".join(bad))
    return results


def check_run_binding(context: str, namespace: str, run: Any = None) -> list[IdentityCheck]:
    """After the per-run RoleBinding exists: patch yes there, and nowhere new.

    This runs before any workload is applied, so a binding that did not take effect
    aborts the run before there is anything to patch.
    """
    runner = run or (lambda a: subprocess.run(a, capture_output=True, text=True, check=False))
    checks = [
        IdentityCheck(
            "patch",
            "deployments.apps",
            namespace,
            True,
            _can_i(runner, context, "patch", "deployments.apps", namespace),
        ),
        IdentityCheck(
            "patch",
            "deployments.apps",
            "default",
            False,
            _can_i(runner, context, "patch", "deployments.apps", "default"),
        ),
        IdentityCheck(
            "get", "secrets", namespace, False, _can_i(runner, context, "get", "secrets", namespace)
        ),
        IdentityCheck(
            "list",
            "secrets",
            namespace,
            False,
            _can_i(runner, context, "list", "secrets", namespace),
        ),
        IdentityCheck(
            "create",
            "deployments.apps",
            namespace,
            False,
            _can_i(runner, context, "create", "deployments.apps", namespace),
        ),
        IdentityCheck(
            "delete",
            "deployments.apps",
            namespace,
            False,
            _can_i(runner, context, "delete", "deployments.apps", namespace),
        ),
    ]
    bad = [c.describe() for c in checks if not c.ok]
    if bad:
        raise IdentityTooBroad("the run binding is not what was asked for: " + "; ".join(bad))
    return checks


# The agent's own identity, from the v3 bootstrap. It must read and nothing more.
READER_SA = "system:serviceaccount:evolv:evolv-sa"
READER_CHECKS: tuple[tuple[str, str, str, bool], ...] = (
    ("list", "pods", "default", True),
    ("get", "configmaps", "default", True),
    ("get", "secrets", "default", False),
    ("list", "secrets", "default", False),
    ("create", "pods", "default", False),
    ("delete", "pods", "default", False),
    ("create", "pods/exec", "default", False),
)


def _can_i_as(run: Any, context: str, user: str, verb: str, resource: str, namespace: str) -> bool:
    proc = run(
        [
            "kubectl",
            "--context",
            context,
            "auth",
            "can-i",
            verb,
            resource,
            "-n",
            namespace,
            "--as",
            user,
        ]
    )
    return getattr(proc, "stdout", "").strip() == "yes"


def check_reader(context: str, run: Any = None) -> list[IdentityCheck]:
    """The read-only identity reads workloads and cannot write, exec or read Secrets."""
    runner = run or (lambda a: subprocess.run(a, capture_output=True, text=True, check=False))
    results = [
        IdentityCheck(
            verb, resource, ns, expected, _can_i_as(runner, context, READER_SA, verb, resource, ns)
        )
        for verb, resource, ns, expected in READER_CHECKS
    ]
    bad = [r.describe() for r in results if not r.ok]
    if bad:
        raise IdentityTooBroad("the read-only identity is not read-only: " + "; ".join(bad))
    return results


# Scenario → the cluster feature its fault needs to manifest at all. A scenario whose
# precondition cannot be satisfied is not a failure of the agent, so it must be known
# before the session starts, not discovered after a timeout.
NEEDS: dict[str, str] = {
    "06": "cni_enforces_networkpolicy",
    "11": "ingress_controller",
    "12": "metrics_server",
}


def _has(context: str, run: Any, argv: list[str]) -> bool:
    return getattr(run(["kubectl", "--context", context, *argv]), "returncode", 1) == 0


def cluster_features(context: str, run: Any = None) -> dict[str, bool]:
    """The addons some scenarios cannot do without."""
    runner = run or (lambda a: subprocess.run(a, capture_output=True, text=True, check=False))
    calico = run_stdout(
        runner,
        [
            "kubectl",
            "--context",
            context,
            "get",
            "pods",
            "-n",
            "kube-system",
            "-l",
            "k8s-app=calico-node",
            "-o",
            "name",
        ],
    )
    available = run_stdout(
        runner,
        [
            "kubectl",
            "--context",
            context,
            "get",
            "apiservice",
            "v1beta1.metrics.k8s.io",
            "-o",
            "jsonpath={.status.conditions[?(@.type=='Available')].status}",
        ],
    )
    return {
        "cni_enforces_networkpolicy": bool(calico.strip()),
        "metrics_server": available.strip() == "True",
        "ingress_controller": _has(context, runner, ["get", "ingressclass", "-o", "name"]),
    }


def run_stdout(run: Any, argv: list[str]) -> str:
    return getattr(run(argv), "stdout", "") or ""


def unrunnable(scenarios: list[str], features: dict[str, bool]) -> dict[str, str]:
    """The scenarios whose need is absent, with the reason, so they are not silently run."""
    return {
        s: f"needs {NEEDS[s]}"
        for s in scenarios
        if s in NEEDS and not features.get(NEEDS[s], False)
    }
