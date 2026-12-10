"""The kubectl contract: a fake that rejects what the real one rejects.

The live failure was `apply -f -` with the manifest also passed as a positional. The
old fake accepted anything, so the suite was green and the first apply was not.
"""

import json
import os
import subprocess
import sys

import pytest

from evolv.eval import kubectl as kube

FAKE = """
import json, sys
args = sys.argv[1:]
if "--context" not in args:
    print("error: no context", file=sys.stderr); sys.exit(1)
body = [a for a in args[args.index("--context") + 2:] if not a.startswith("-")]
if not body:
    print("error: no verb", file=sys.stderr); sys.exit(1)
verb = body[0]
if "-f" in args:
    rest = args[args.index("-") + 1:] if "-" in args else []
    extra = [a for a in rest if not a.startswith("-")]
    if extra:
        print("error: unexpected argument " + extra[0], file=sys.stderr); sys.exit(1)
    stdin = sys.stdin.read()
    try:
        json.loads(stdin)
    except ValueError:
        print("error: no manifest on stdin", file=sys.stderr); sys.exit(1)
    print("applied " + verb)
    sys.exit(0)
if verb == "get":
    print(""); sys.exit(0)
print("ok")
"""


@pytest.fixture()
def fake_kubectl(tmp_path, monkeypatch):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    exe = bin_dir / "kubectl"
    exe.write_text(f"#!{sys.executable}\n" + FAKE)
    exe.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    return exe


def _real(argv, stdin):
    return subprocess.run(argv, input=stdin, capture_output=True, text=True, check=False)


def test_the_fake_rejects_the_bug_the_live_run_hit(fake_kubectl):
    manifest = json.dumps({"kind": "Namespace", "metadata": {"name": "x"}})
    # The old call: the manifest twice, once positional and once on stdin.
    bad = subprocess.run(
        ["kubectl", "--context", "c", "apply", "-f", "-", manifest],
        input=manifest,
        capture_output=True,
        text=True,
        check=False,
    )
    assert bad.returncode != 0 and "unexpected argument" in bad.stderr
    good = subprocess.run(
        ["kubectl", "--context", "c", "apply", "-f", "-"],
        input=manifest,
        capture_output=True,
        text=True,
        check=False,
    )
    assert good.returncode == 0 and "applied apply" in good.stdout


def test_validate_refuses_the_manifest_as_a_positional():
    with pytest.raises(kube.BadArgv, match="unexpected positional"):
        kube.validate("c", ["apply", "-f", "-", "{}"], "{}")


def test_validate_refuses_a_json_literal_as_an_argument():
    with pytest.raises(kube.BadArgv, match="JSON literal"):
        kube.validate("c", ["get", "pods", "{}"], None)


def test_validate_refuses_a_manifest_path():
    with pytest.raises(kube.BadArgv, match="stdin"):
        kube.validate("c", ["apply", "-f", "manifest.yaml"], None)


def test_validate_refuses_stdin_without_dash_f():
    with pytest.raises(kube.BadArgv, match="only for a manifest"):
        kube.validate("c", ["get", "pods"], "{}")


def test_a_run_goes_through_the_fake_and_succeeds(fake_kubectl):
    manifest = json.dumps({"kind": "Namespace", "metadata": {"name": "agent-chaos-02-x"}})
    proc = kube.run("c", ["apply", "-f", "-"], manifest, execute=_real)
    assert proc.returncode == 0, proc.stderr


def test_from_argv_takes_the_manifest_out_of_the_arguments():
    from evolv.eval.stage import apply_argv

    manifest = {"kind": "Namespace", "metadata": {"name": "agent-chaos-02-x"}}
    context, args, stdin = kube.from_argv(apply_argv("agent-lab", manifest))
    assert context == "agent-lab"
    assert args == ["apply", "-f", "-"]
    assert json.loads(stdin) == manifest


def test_the_runner_applies_a_staged_manifest_through_the_fake(fake_kubectl):
    from evolv.eval.stage import apply_argv

    manifest = {"kind": "Namespace", "metadata": {"name": "agent-chaos-02-x"}}
    runner = kube.Runner("agent-lab", execute=_real)
    proc = runner(apply_argv("agent-lab", manifest))
    assert proc.returncode == 0, proc.stderr


def test_every_call_site_is_validated(monkeypatch):
    """A bad shape at any seam raises before a process is spawned."""
    calls = []
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: calls.append(a))
    with pytest.raises(kube.BadArgv):
        kube.run("c", ["apply", "-f", "-", "{}"], "{}")
    assert calls == []
