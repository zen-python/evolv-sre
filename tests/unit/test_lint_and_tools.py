import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from evolv.security.ast_lint import lint_script
from evolv.tools.manifest import Manifest, Param, Provenance, ToolRegistry

OK = "import k8s_ro\nprint(k8s_ro.list('v1','pods',namespace='x'))\n"


def test_allowed_script_passes():
    assert lint_script(OK).ok


@pytest.mark.parametrize(
    "code",
    [
        "import os",
        "import subprocess",
        "eval('1')",
        "exec('x=1')",
        "open('/etc/passwd')",
        "__import__('os')",
        "x = ().__class__",
        "getattr(k8s_ro, name)",
        "breakpoint()",
        "input()",
        "import socket",
        "compile('1','x','eval')",
    ],
)
def test_rejected(code):
    assert not lint_script(code).ok


def test_line_cap():
    assert not lint_script("x = 1\n" * 201).ok


@settings(max_examples=50, deadline=None)
@given(st.text(max_size=200))
def test_lint_never_raises(code):
    res = lint_script(code)
    assert isinstance(res.ok, bool)


def _manifest(name, sha, **kw):
    return Manifest(
        name=name,
        description="d",
        params={"namespace": Param(required=True)},
        sha256=sha,
        api_calls=["GET /api/v1/namespaces/x/pods"],
        provenance=Provenance(
            incident="i", cluster_fp="fp", approved_by="op", approved_at="t", model="m"
        ),
        **kw,
    )


def test_registry_refuses_tampered_hash(tmp_path):
    reg = ToolRegistry(tmp_path / "tools")
    reg.write(_manifest("list_pods", "0" * 64), OK)
    assert "list_pods" in reg.scan()  # write pins the real hash
    (tmp_path / "tools" / "list_pods" / "run.py").write_text(OK + "print('tampered')\n")
    assert "list_pods" not in reg.scan()
    assert "hash mismatch" in reg.errors()["list_pods"]


def test_registry_accepts_matching_hash(tmp_path):
    import hashlib

    reg = ToolRegistry(tmp_path / "tools")
    reg.write(_manifest("list_pods", "0" * 64), OK)
    data = (tmp_path / "tools" / "list_pods" / "manifest.yaml").read_text()
    assert hashlib.sha256(OK.encode()).hexdigest() in data
    assert "list_pods" in reg.scan()


def test_manifest_rejects_bad_names_and_calls():
    with pytest.raises(ValueError):
        _manifest("Bad-Name", "0" * 64)
    with pytest.raises(ValueError):
        Manifest(
            name="ok_name",
            description="d",
            sha256="0" * 64,
            api_calls=["DELETE /api/v1/pods"],
            provenance=Provenance(
                incident="i", cluster_fp="f", approved_by="o", approved_at="t", model="m"
            ),
        )


def test_rollback_restores_previous_version(tmp_path):
    import hashlib
    import subprocess

    reg = ToolRegistry(tmp_path / "tools")
    v1 = OK
    reg.write(_manifest("list_pods", hashlib.sha256(v1.encode()).hexdigest()), v1)
    d = tmp_path / "tools" / "list_pods"
    g = ["git", "-C", str(tmp_path / "tools")]
    subprocess.run([*g, "add", "-A"], check=True)
    subprocess.run(
        [*g, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "v1"], check=True
    )
    v2 = OK + "print('v2')\n"
    reg.write(_manifest("list_pods", hashlib.sha256(v2.encode()).hexdigest()), v2)
    subprocess.run([*g, "add", "-A"], check=True)
    subprocess.run(
        [*g, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "v2"], check=True
    )
    assert "v2" in (d / "run.py").read_text()
    reg.rollback("list_pods", "HEAD~1")
    assert (d / "run.py").read_text() == v1
    assert "list_pods" in reg.scan()
