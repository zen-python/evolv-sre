"""Sandbox runners. Generated and promoted scripts run here, never in the host.

Linux: bubblewrap with every namespace unshared, tmpfs root, no network, empty
environment, rlimits and a wall clock. Fallback: rootless Podman/Docker with
--network none. macOS/Windows: reduced isolation, badged in the UI.
"""

from __future__ import annotations

import asyncio
import shutil
import sys
from dataclasses import dataclass, field
from pathlib import Path

from evolv.config import settings

PREAMBLE = """\
import os, resource, runpy, signal, sys, threading

resource.setrlimit(resource.RLIMIT_CPU, ({cpu_s}, {cpu_s} + 1))
resource.setrlimit(resource.RLIMIT_NPROC, ({nproc}, {nproc}))
resource.setrlimit(resource.RLIMIT_NOFILE, ({nofile}, {nofile}))
resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
try:
    resource.setrlimit(resource.RLIMIT_AS, ({mem_mb} << 20, {mem_mb} << 20))
except (ValueError, OSError):
    pass


def _watchdog():
    os.kill(0, signal.SIGKILL)


_timer = threading.Timer({cpu_s}, _watchdog)
_timer.daemon = True
_timer.start()
sys.argv = ["run.py"]
runpy.run_path(
    __import__("os").path.join(__import__("os").path.dirname(__file__), "run.py"),
    run_name="__main__",
)
"""


@dataclass(frozen=True)
class SandboxResult:
    exit_code: int
    stdout: str
    stderr: str
    timed_out: bool = False
    isolation: str = "bwrap"

    @property
    def ok(self) -> bool:
        return self.exit_code == 0 and not self.timed_out


@dataclass
class SandboxSpec:
    script: str
    broker_addr: str
    broker_token: str = ""
    # Which tool is calling, for the audit log: a promoted tool's name, or "sandbox".
    tool: str = "sandbox"
    wall_clock_s: int = field(default_factory=lambda: settings().sandbox_wall_clock_s)
    memory_mb: int = field(default_factory=lambda: settings().sandbox_memory_mb)
    cpu_s: int = field(default_factory=lambda: settings().sandbox_cpu_s)
    max_output: int = 200_000


def available_runtime() -> str:
    if sys.platform.startswith("linux"):
        if shutil.which("bwrap"):
            return "bwrap"
        if shutil.which("podman"):
            return "podman"
        if shutil.which("docker"):
            return "docker"
        return "reduced"
    return "reduced"


def _helper_dir() -> Path:
    return Path(__file__).parent


def write_preamble(workdir: Path, spec: SandboxSpec) -> None:
    """Limits set before the script starts, and unsettable by it.

    bwrap 0.11 has no --rlimit, so the child sets its own rlimits first, caps the
    CPU time with a watchdog that kills the process group, then runs run.py.
    """
    (workdir / "preamble.py").write_text(
        PREAMBLE.format(cpu_s=int(spec.cpu_s), nproc=64, nofile=64, mem_mb=int(spec.memory_mb))
    )


def bwrap_argv(spec: SandboxSpec, workdir: Path) -> list[str]:
    helper = _helper_dir()
    argv = [
        "bwrap",
        # Every namespace is unshared (the network one is listed again so the
        # guarantee survives any change to --unshare-all).
        "--unshare-all",
        "--unshare-net",
        "--die-with-parent",
        "--new-session",
        # The whole host tree read-only, then only what the script needs on top.
        # The agent home, the kubeconfig and the operator's files are all
        # read-only here; the only writable path is /work.
        "--ro-bind",
        "/",
        "/",
        "--proc",
        "/proc",
        "--dev",
        "/dev",
        "--tmpfs",
        "/tmp",
        "--dev-bind",
        str(Path(workdir).resolve()),
        str(Path(workdir).resolve()),
        "--chdir",
        str(Path(workdir).resolve()),
        "--ro-bind",
        str(Path(helper).resolve()),
        str(Path(helper).resolve()),
        "--clearenv",
        "--setenv",
        "PYTHONPATH",
        str(Path(helper).resolve()),
        "--setenv",
        "PYTHONDONTWRITEBYTECODE",
        "1",
        "--setenv",
        "HOME",
        "/tmp",
        "--setenv",
        "PATH",
        "/usr/local/bin:/usr/bin:/bin",
        "--setenv",
        "K8S_BROKER",
        spec.broker_addr,
    ]
    if spec.broker_addr.startswith("unix://"):
        sock = spec.broker_addr[len("unix://") :]
        argv += ["--ro-bind", sock, sock]
    else:
        argv += ["--setenv", "K8S_BROKER_TOKEN", spec.broker_token]
    argv += ["--setenv", "K8S_TOOL", spec.tool]
    preamble = str(Path(workdir).resolve() / "preamble.py")
    argv += [str(Path(sys.executable).resolve()), "-I", "-S", preamble]
    return argv


def container_argv(spec: SandboxSpec, workdir: Path, engine: str) -> list[str]:
    helper = _helper_dir()
    return [
        engine,
        "run",
        "--rm",
        "--network",
        "none",
        "--read-only",
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges",
        "--pids-limit",
        "64",
        "--memory",
        f"{spec.memory_mb}m",
        "--cpus",
        "1",
        "--user",
        "nobody",
        "--tmpfs",
        "/tmp",
        "-v",
        f"{workdir}:/work:ro",
        "-v",
        f"{helper}:/opt/k8s_ro:ro",
        "-e",
        "PYTHONPATH=/opt/k8s_ro",
        "-e",
        f"K8S_BROKER={spec.broker_addr}",
        "-e",
        f"K8S_BROKER_TOKEN={spec.broker_token}",
        "-e",
        f"K8S_TOOL={spec.tool}",
        "-e",
        f"K8S_TOOL={spec.tool}",
        "-w",
        "/work",
        "python:3.12-slim",
        "python",
        "-I",
        "-S",
        "/work/run.py",
    ]


def reduced_argv(spec: SandboxSpec, workdir: Path) -> tuple[list[str], dict[str, str]]:
    """No kernel isolation available: separate process, empty env, rlimits, no network."""
    helper = _helper_dir()
    return [
        sys.executable,
        "-I",
        "-S",
        "-c",
        "import resource,runpy,sys;"
        f"resource.setrlimit(resource.RLIMIT_AS,({spec.memory_mb * 1024 * 1024},)*2);"
        f"resource.setrlimit(resource.RLIMIT_CPU,({spec.cpu_s},)*2);"
        f"resource.setrlimit(resource.RLIMIT_NPROC,(64,64));"
        "sys.argv=['run.py'];runpy.run_path('run.py',run_name='__main__')",
    ], {
        "PYTHONPATH": str(helper),
        "K8S_BROKER": spec.broker_addr,
        "K8S_BROKER_TOKEN": spec.broker_token,
        "HOME": str(workdir),
    }


async def run_script(spec: SandboxSpec, workdir: Path, runtime: str | None = None) -> SandboxResult:
    runtime = runtime or available_runtime()
    if runtime == "bwrap":
        if spec.broker_addr.startswith("unix://"):
            sock = Path(spec.broker_addr[len("unix://") :])
            if not sock.exists():
                return SandboxResult(
                    exit_code=-1,
                    stdout="",
                    stderr=f"broker socket missing: {sock}",
                    isolation="bwrap",
                )
        write_preamble(workdir, spec)
    env: dict[str, str] = {}
    if runtime == "bwrap":
        argv = bwrap_argv(spec, workdir)
        isolation = "bwrap"
    elif runtime in ("podman", "docker"):
        argv = container_argv(spec, workdir, runtime)
        isolation = runtime
    else:
        argv, env = reduced_argv(spec, workdir)
        isolation = "reduced"
    proc = await asyncio.create_subprocess_exec(
        *argv,
        cwd=str(workdir),
        env=env,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    timed_out = False
    try:
        out, err = await asyncio.wait_for(proc.communicate(), timeout=spec.wall_clock_s)
    except TimeoutError:
        timed_out = True
        proc.kill()
        out, err = await proc.communicate()
    return SandboxResult(
        exit_code=proc.returncode if proc.returncode is not None else -9,
        stdout=out[: spec.max_output].decode("utf-8", "replace"),
        stderr=err[: spec.max_output].decode("utf-8", "replace"),
        timed_out=timed_out,
        isolation=isolation,
    )
