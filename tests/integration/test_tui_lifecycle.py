"""The TUI's checkpointer must close once, on every exit path.

Ctrl+C on `esre tui` used to end with
    RuntimeError: aclose(): asynchronous generator is already running
because the loop finalized the saver's generator at shutdown and then close()
tried to finalize it again.
"""

from pathlib import Path

import pytest

from evolv.tui.runner import Session


class _Runtime:
    closed = 0

    async def connect(self, context: str) -> None:
        pass

    async def close(self) -> None:
        type(self).closed += 1

    checkpointer = None


@pytest.fixture()
def session(tmp_path: Path, monkeypatch) -> Session:
    monkeypatch.setenv("EVOLV_HOME", str(tmp_path))
    s = Session.__new__(Session)  # skip __post_init__: no real Runtime or cluster
    s.context = "minikube"
    s.thread_id = ""
    s._graph = None
    s._saver = None
    s._saver_cm = None
    s.runtime = _Runtime()
    return s


class _CM:
    """A checkpointer context manager that records how often it is exited."""

    def __init__(self, error: Exception | None = None) -> None:
        self.exits = 0
        self.error = error

    async def __aexit__(self, *exc) -> None:
        self.exits += 1
        if self.error:
            raise self.error


async def test_close_is_idempotent(session):
    cm = _CM()
    session._saver_cm = cm
    await session.close()
    await session.close()
    assert cm.exits == 1


async def test_close_tolerates_a_generator_the_loop_already_finalized(session):
    cm = _CM(RuntimeError("aclose(): asynchronous generator is already running"))
    session._saver_cm = cm
    await session.close()  # must not raise
    assert session._saver_cm is None


async def test_close_still_raises_other_failures(session):
    session._saver_cm = _CM(RuntimeError("disk I/O error"))
    with pytest.raises(RuntimeError, match="disk I/O"):
        await session.close()


async def test_the_app_closes_its_session_on_unmount():
    from evolv.tui.app import AgentApp

    closed = []

    class _Session:
        async def close(self):
            closed.append(True)

    app = AgentApp(context=None)
    app.session = _Session()
    await AgentApp.on_unmount(app)
    assert closed == [True]
