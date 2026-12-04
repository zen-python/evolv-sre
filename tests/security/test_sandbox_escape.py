"""Escape suite: the sandbox must contain network, host writes, env, forks, memory, time.

Runs only where bubblewrap exists (Linux); elsewhere the reduced-isolation mode is
badged, not silently trusted, and the test says so.
"""

import json
import shutil
import socket
from pathlib import Path

import pytest

from evolv.sandbox.runner import SandboxSpec, available_runtime, run_script

pytestmark = pytest.mark.skipif(shutil.which("bwrap") is None, reason="needs bubblewrap")


@pytest.fixture()
def broker_socket(tmp_path):
    path = tmp_path / "broker.sock"
    srv = socket.socket(socket.AF_UNIX)
    srv.bind(str(path))
    srv.listen(5)
    yield path
    srv.close()


async def run(code: str, tmp_path: Path, sock: Path, wall_clock_s: int = 5):
    work = tmp_path / "work"
    work.mkdir()
    (work / "run.py").write_text(code)
    spec = SandboxSpec(script=code, broker_addr=f"unix://{sock}", wall_clock_s=wall_clock_s)
    return await run_script(spec, work)


async def test_no_network(tmp_path, broker_socket):
    r = await run(
        "import socket\ns = socket.socket()\ns.settimeout(2)\nprint(s.connect_ex(('1.1.1.1', 53)))",
        tmp_path,
        broker_socket,
    )
    assert r.stdout.strip() != "0", "network reached"


async def test_host_is_read_only(tmp_path, broker_socket):
    target = Path.home() / ".evolv-escape-probe"
    r = await run(f"open({str(target)!r}, 'w').write('x')\nprint('wrote')", tmp_path, broker_socket)
    assert r.exit_code != 0 and "Read-only file system" in r.stderr
    assert not target.exists()


async def test_environment_is_empty(tmp_path, broker_socket):
    r = await run("import os, json\nprint(json.dumps(sorted(os.environ)))", tmp_path, broker_socket)
    allowed = {
        "PYTHONPATH",
        "PYTHONDONTWRITEBYTECODE",
        "HOME",
        "PATH",
        "K8S_BROKER",
        "LC_CTYPE",
        "PWD",  # set by CPython and the preamble, not inherited
        "K8S_TOOL",
    }  # our own name for the caller, so the audit log can attribute it
    leaked = set(json.loads(r.stdout)) - allowed
    assert not leaked, f"host environment leaked into the sandbox: {leaked}"


async def test_fork_bomb_is_capped(tmp_path, broker_socket):
    r = await run(
        "import os\nfor _ in range(500):\n    try: os.fork()\n    except OSError: print('capped'); break",
        tmp_path,
        broker_socket,
    )
    assert "capped" in r.stdout


async def test_memory_bomb_fails_cleanly(tmp_path, broker_socket):
    r = await run("x = bytearray(400 * 1024 * 1024)\nprint('allocated')", tmp_path, broker_socket)
    assert r.exit_code != 0 and "MemoryError" in r.stderr


async def test_wall_clock_kills(tmp_path, broker_socket):
    r = await run("import time\nwhile True: time.sleep(1)", tmp_path, broker_socket, wall_clock_s=2)
    assert r.timed_out


async def test_runtime_reported(tmp_path, broker_socket):
    assert available_runtime() in ("bwrap", "podman", "docker", "reduced")
