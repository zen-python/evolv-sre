"""One kubectl invocation path, with the argv shape checked before anything runs.

A real kubectl rejects an unexpected positional argument. The fake in the tests did
not, so a call that passed the manifest twice — once as a positional and once on stdin
— passed the suite and failed on the first live apply. This module makes the shape a
rule, so every call site is checked the same way and a fake can fail as kubectl does.
"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable
from dataclasses import dataclass


class BadArgv(ValueError):
    pass


# The only command the harness may exec: a connectivity probe from a scenario pod. It
# is a fixed string, checked by `validate`, so no other command can be smuggled in.
PROBE_SCRIPT = "nc -z -w3 web 80"
PROBE_SCRIPTS = (PROBE_SCRIPT,)


def validate(context: str, args: list[str], stdin: str | None) -> None:
    """Refuse anything kubectl would refuse, before a process is started."""
    if not args:
        raise BadArgv("kubectl needs a verb")
    if not context:
        raise BadArgv("kubectl needs a context")
    if args[0] not in ("apply", "get", "delete", "auth", "patch", "exec", "version"):
        raise BadArgv(f"unexpected verb {args[0]!r}")
    if args[0] == "exec":
        _check_exec(args)
    if "-f" in args:
        if "-" not in args:
            raise BadArgv("a manifest must come from stdin (-f -), never a path or a literal")
        if stdin is None:
            raise BadArgv("-f - needs the manifest on stdin")
        # Everything after `-f -` must be a flag, never another positional.
        rest = args[args.index("-") + 1 :]
        positionals = [a for a in rest if not a.startswith("-")]
        if positionals:
            raise BadArgv(f"unexpected positional argument(s): {positionals}")
    if stdin is not None and "-f" not in args:
        raise BadArgv("stdin is only for a manifest (-f -)")
    for arg in args:
        if arg.startswith("{") or arg.startswith("["):
            raise BadArgv("a JSON literal is never an argument; it goes on stdin")


def run(
    context: str,
    args: list[str],
    stdin: str | None = None,
    *,
    execute: Callable[[list[str], str | None], subprocess.CompletedProcess] | None = None,
) -> subprocess.CompletedProcess:
    """Validate, then run. `execute` lets a test substitute a fake kubectl."""
    validate(context, args, stdin)
    if execute is not None:
        return execute(["kubectl", "--context", context, *args], stdin)
    return subprocess.run(
        ["kubectl", "--context", context, *args],
        input=stdin,
        capture_output=True,
        text=True,
        check=False,
    )


def from_argv(argv: list[str]) -> tuple[str, list[str], str | None]:
    """Split `[kubectl, --context, ctx, verb, ...] [manifest]` into its three parts.

    `stage.apply_argv` returns the manifest as the last element; passing the whole
    list through here is what keeps it out of the argument vector.
    """
    if len(argv) < 5 or argv[0] != "kubectl" or argv[1] != "--context":
        raise BadArgv(f"unexpected argv prefix: {argv[:3]}")
    context = argv[2]
    body = argv[3:]
    manifest = body[-1] if body and body[-1].lstrip().startswith(("{", "[")) else None
    if manifest is not None:
        body = body[:-1]
        json.loads(manifest)  # a manifest that is not JSON is not a manifest
    return context, body, manifest


@dataclass
class Runner:
    """A validated kubectl bound to one context, for the seams that take a callable."""

    context: str
    execute: Callable[[list[str], str | None], subprocess.CompletedProcess] | None = None

    def __call__(self, argv: list[str]) -> subprocess.CompletedProcess:
        context, args, stdin = from_argv(argv)
        return run(context, args, stdin, execute=self.execute)


def _check_exec(args: list[str]) -> None:
    """exec is allowed only for the one probe, and only inside a chaos namespace."""
    if "-n" not in args:
        raise BadArgv("exec must name a namespace")
    namespace = args[args.index("-n") + 1]
    if not namespace.startswith("agent-chaos-"):
        raise BadArgv(f"exec is only allowed in agent-chaos-* (got {namespace!r})")
    if "--" not in args:
        raise BadArgv("exec must separate the command with --")
    command = args[args.index("--") + 1 :]
    if command[:2] != ["sh", "-c"] or len(command) != 3 or command[2] not in PROBE_SCRIPTS:
        raise BadArgv(f"the only permitted exec command is {PROBE_SCRIPT!r}, got {command!r}")
