"""Kubeconfig contexts, cluster fingerprint and thread IDs. Read-only."""

from __future__ import annotations

import hashlib
import os
import ssl
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

import yaml


def kubeconfig_path() -> Path:
    env = os.environ.get("KUBECONFIG")
    if env:
        return Path(env.split(os.pathsep)[0])
    return Path.home() / ".kube" / "config"


@dataclass(frozen=True)
class ContextInfo:
    name: str
    cluster: str
    server: str
    user: str
    namespace: str | None


def load_kubeconfig(path: Path | None = None) -> dict:
    path = path or kubeconfig_path()
    if not path.exists():
        return {}
    return yaml.safe_load(path.read_text()) or {}


def contexts(cfg: dict | None = None) -> list[ContextInfo]:
    cfg = cfg if cfg is not None else load_kubeconfig()
    clusters = {c["name"]: c["cluster"] for c in cfg.get("clusters") or []}
    users = {u["name"]: u["user"] for u in cfg.get("users") or []}
    out = []
    for ctx in cfg.get("contexts") or []:
        c = ctx.get("context") or {}
        cluster = clusters.get(c.get("cluster", ""), {}) or {}
        out.append(
            ContextInfo(
                name=ctx["name"],
                cluster=c.get("cluster", ""),
                server=cluster.get("server", ""),
                user=(users.get(c.get("user", ""), {}) or {}).get("name") or c.get("user", ""),
                namespace=c.get("namespace"),
            )
        )
    return out


def current_context(cfg: dict | None = None) -> str | None:
    cfg = cfg if cfg is not None else load_kubeconfig()
    return cfg.get("current-context")


def get_context(name: str, cfg: dict | None = None) -> ContextInfo | None:
    for c in contexts(cfg):
        if c.name == name:
            return c
    return None


def client_cert_for(context: str, cfg: dict | None = None) -> tuple[str, str] | None:
    """The context user's client certificate pair, for identities that carry one."""
    cfg = cfg if cfg is not None else load_kubeconfig()
    want = {c["name"]: (c.get("context") or {}).get("user") for c in cfg.get("contexts") or []}
    for entry in cfg.get("users") or []:
        if entry["name"] != want.get(context):
            continue
        user = entry.get("user") or {}
        cert, key = user.get("client-certificate"), user.get("client-key")
        if cert and key:
            base = kubeconfig_path().parent
            return (
                str(Path(os.path.expanduser(cert)) if Path(cert).is_absolute() else base / cert),
                str(Path(os.path.expanduser(key)) if Path(key).is_absolute() else base / key),
            )
    return None


def tls_for(context: str, cfg: dict | None = None) -> ssl.SSLContext:
    """One trust store and identity for every client that talks to this context.

    The certificate pair must go into the SSL context itself: httpx's `cert=`
    parameter is ignored when `verify` is a path, and the API server then sees an
    anonymous client and refuses every request.
    """
    ca = ca_for(context, cfg)
    ctx = ssl.create_default_context(cafile=ca if isinstance(ca, str) else None)
    if ca is False:
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
    pair = client_cert_for(context, cfg)
    if pair is not None:
        ctx.load_cert_chain(*pair)
    return ctx


def ca_for(context: str, cfg: dict | None = None) -> str | bool:
    """What httpx must verify against: the context's CA bundle, or the system store.

    A private CA (Minikube, kind, most on-prem clusters) is only in the kubeconfig,
    so an httpx client built without this cannot reach the API server at all.
    """
    cfg = cfg if cfg is not None else load_kubeconfig()
    want = {c["name"]: (c.get("context") or {}).get("cluster") for c in cfg.get("contexts") or []}
    for entry in cfg.get("clusters") or []:
        if entry["name"] != want.get(context):
            continue
        cluster = entry.get("cluster") or {}
        if cluster.get("certificate-authority"):
            path = Path(os.path.expanduser(cluster["certificate-authority"]))
            return str(path if path.is_absolute() else kubeconfig_path().parent / path)
        if cluster.get("certificate-authority-data"):
            import base64
            import tempfile

            path = Path(tempfile.gettempdir()) / f"evolv-ca-{context}.crt"
            path.write_bytes(base64.b64decode(cluster["certificate-authority-data"]))
            path.chmod(0o600)
            return str(path)
        return not cluster.get("insecure-skip-tls-verify", False)
    return True


def fingerprint(namespace_uid: str, server: str) -> str:
    """Stable cluster identity: kube-system UID plus API server URL.

    Context names are display labels only and may be reused for another cluster.
    """
    return hashlib.sha256(f"{namespace_uid}|{server}".encode()).hexdigest()[:16]


def thread_id(cluster_fp: str) -> str:
    return f"{cluster_fp[:8]}:{uuid.uuid4()}"


class KubeconfigWatcher:
    """Announces kubeconfig changes by mtime; no polling thread of its own."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or kubeconfig_path()
        self._mtime = self._stat()

    def _stat(self) -> float:
        try:
            return self.path.stat().st_mtime
        except OSError:
            return 0.0

    def changed(self) -> bool:
        now = self._stat()
        if now != self._mtime:
            self._mtime = now
            return True
        return False

    @staticmethod
    def now() -> float:
        return time.time()
