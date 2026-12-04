"""A private CA in the kubeconfig must reach the HTTP clients, or nothing connects."""

import base64
from pathlib import Path

from evolv.cluster import ca_for, client_cert_for


def _cfg(tmp_path: Path, cluster: dict, user: dict | None = None) -> dict:
    return {
        "clusters": [{"name": "c", "cluster": cluster}],
        "users": [{"name": "u", "user": user or {}}],
        "contexts": [{"name": "ctx", "context": {"cluster": "c", "user": "u"}}],
    }


def test_certificate_authority_path_is_resolved_against_the_kubeconfig(tmp_path, monkeypatch):
    monkeypatch.setenv("KUBECONFIG", str(tmp_path / "config"))
    (tmp_path / "config").write_text("")
    cfg = _cfg(tmp_path, {"certificate-authority": "ca.crt"})
    assert ca_for("ctx", cfg) == str(tmp_path / "ca.crt")


def test_inline_certificate_authority_data_is_written_for_httpx(tmp_path):
    data = base64.b64encode(b"-----BEGIN CERTIFICATE-----\n").decode()
    path = Path(ca_for("ctx", _cfg(tmp_path, {"certificate-authority-data": data})))
    assert path.read_bytes().startswith(b"-----BEGIN CERTIFICATE-----")
    assert path.stat().st_mode & 0o077 == 0, "a private CA copy must not be world readable"


def test_an_unverifiable_cluster_asks_for_no_verification(tmp_path):
    assert ca_for("ctx", _cfg(tmp_path, {"insecure-skip-tls-verify": True})) is False
    assert ca_for("ctx", _cfg(tmp_path, {})) is True
    assert ca_for("missing", _cfg(tmp_path, {})) is True


def test_client_certificates_come_from_the_context_user(tmp_path, monkeypatch):
    monkeypatch.setenv("KUBECONFIG", str(tmp_path / "config"))
    (tmp_path / "config").write_text("")
    cfg = _cfg(tmp_path, {}, {"client-certificate": "client.crt", "client-key": "client.key"})
    assert client_cert_for("ctx", cfg) == (
        str(tmp_path / "client.crt"),
        str(tmp_path / "client.key"),
    )
    assert client_cert_for("ctx", _cfg(tmp_path, {})) is None
