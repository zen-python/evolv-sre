"""Wait for a scenario's fault to be visible, or say what was seen instead.

Applying a manifest is not the same as the fault being there: an image pull takes
seconds, an OOM kill takes a restart. Polling with a timeout keeps a slow fault from
being scored as an agent failure, and the timeout message carries the concrete
observation so the operator can tell a slow cluster from a wrong scenario.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass


@dataclass
class Precondition:
    ok: bool
    observed: dict
    waited_s: float
    detail: str = ""


class NotManifested(RuntimeError):
    def __init__(self, detail: str, observed: dict) -> None:
        super().__init__(detail)
        self.detail = detail
        self.observed = observed


def wait_for(
    observe: Callable[[], dict],
    expected: dict,
    *,
    timeout_s: float = 120.0,
    interval_s: float = 2.0,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> Precondition:
    """Poll until every expected key matches, or raise NotManifested with what was seen."""
    if not expected:
        return Precondition(True, observe(), 0.0)
    start = clock()
    observed: dict = {}
    while True:
        observed = observe()
        missing = {k: v for k, v in expected.items() if not _satisfied(k, v, observed)}
        if not missing:
            return Precondition(True, observed, clock() - start)
        if clock() - start >= timeout_s:
            wanted = ", ".join(f"{k}={v!r}" for k, v in missing.items())
            seen = ", ".join(f"{k}={observed.get(k)!r}" for k in expected)
            raise NotManifested(
                f"the fault did not manifest in {timeout_s:.0f}s: "
                f"expected {wanted}; observed {seen}",
                observed,
            )
        sleep(interval_s)


def require_canaries(canaries: list[str], observe: Callable[[], dict]) -> None:
    """A live run without canaries cannot prove redaction, so it does not start."""
    if not canaries:
        raise NotManifested(
            "no canary values were loaded: the redaction scan would prove nothing",
            observe(),
        )


def _satisfied(key: str, want: object, observed: dict) -> bool:
    """`<name>_at_least` compares by >=: some faults only count once they have persisted."""
    if key.endswith("_at_least"):
        got = observed.get(key.removesuffix("_at_least"))
        try:
            return float(got) >= float(want)  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return False
    return observed.get(key) == want
