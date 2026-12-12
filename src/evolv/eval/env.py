"""What a live run may see in its environment: three variables, nothing else.

`source ~/.zshrc` loads everything the shell holds. A live run inherits that unless
it is narrowed, and a child process or a subprocess inherits it again. This builds the
smallest environment that works: the credential variable, PATH and HOME.
"""

from __future__ import annotations

import os
from collections.abc import Mapping

# The credential, the model endpoint, both spellings of the three proxy variables, and
# the two path variables a subprocess needs. Everything else is dropped, including
# anything a shell profile exported.
ALLOWED = (
    "OPENAI_API_KEY",
    "PATH",
    "HOME",
    "EVOLV_BASE_URL",
    "HTTPS_PROXY",
    "HTTP_PROXY",
    "NO_PROXY",
    "https_proxy",
    "http_proxy",
    "no_proxy",
)
# Never printed, only named.
SECRET_NAMES = ("OPENAI_API_KEY",)


def allowlisted(
    source: Mapping[str, str] | None = None, key_env: str = "OPENAI_API_KEY"
) -> dict[str, str]:
    """Only the allowed variables, from `source` (default: this process)."""
    src = os.environ if source is None else source
    names = tuple(dict.fromkeys((*ALLOWED, key_env)))
    return {name: src[name] for name in names if name in src}


def describe(source: Mapping[str, str] | None = None) -> str:
    """What was passed on, by name and count. Never a value."""
    passed = allowlisted(source)
    names = ", ".join(sorted(passed)) or "none"
    return (
        f"env: {len(passed)} passed ({names}); {len(ALLOWED) - len(passed)} unset of {len(ALLOWED)}"
    )


def sandbox_env() -> dict[str, str]:
    """A sandbox child gets no credential at all: it talks to the broker instead."""
    return {}


def redact_env(
    env: Mapping[str, str], secret_names: tuple[str, ...] = ALLOWED[:1]
) -> dict[str, str]:
    """An environment safe to print: secret values replaced, names kept."""
    return {k: ("***" if k in secret_names else v) for k, v in env.items()}
