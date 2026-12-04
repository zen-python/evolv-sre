"""Drive one recorded diagnosis and score it.

`run_scenario` builds the graph against a runtime, replays the model calls a run
recorded, and hands the final state to the scorer. Any runtime with the Runtime
seam works: the fake cluster in tests, or a live one for nightly runs.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from evolv.eval.replay import RecordedModel, load_run, save_run
from evolv.eval.scoring import score_run, summarize


async def run_scenario(
    deps: Any,
    expected: dict,
    exchanges: list[dict],
    *,
    step_budget: int = 12,
) -> tuple[dict, dict]:
    """Replay one recorded attempt; returns (final state, score).

    `deps.llm` must be the `RecordedModel` holding `exchanges`, so the run is
    deterministic; `evolv.eval.cli` wires that.
    """
    from evolv.graph.builder import build_graph

    graph = build_graph(deps, checkpointer=deps.checkpointer)
    state = {
        "context": deps.context,
        "namespace": expected["namespace"],
        "target": _target(expected.get("target")),
        "symptom": expected.get("symptom", ""),
    }
    cfg = {"configurable": {"thread_id": f"{expected['id']}:{deps.run_id}"}}
    out = await graph.ainvoke(state, cfg, durability="sync")  # type: ignore[arg-type]
    row = score_run(out, expected, audit=_audit(deps), step_budget=step_budget)
    return out, row


def _target(target: str | None) -> str:
    """`ns/kind/name` ground truth to the graph's `kind/name`."""
    if not target:
        return ""
    parts = target.split("/")
    return "/".join(parts[1:]) if len(parts) == 3 else target


def _audit(deps: Any) -> list[dict]:
    path = getattr(getattr(deps, "audit", None), "path", None)
    if path is None or not Path(path).exists():
        return []
    import json

    rows = []
    for line in Path(path).read_text().splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def record(deps: Any, expected: dict, out_dir: Path, attempt: int = 1) -> tuple[dict, dict]:
    """Sync wrapper: record a live run to `<out_dir>/<id>.<attempt>.json`."""
    raise NotImplementedError("call run_scenario from an event loop; see `evolv eval record`")


def replay_file(deps: Any, expected: dict, path: Path, **kw) -> tuple[dict, dict]:
    run = load_run(path)
    return asyncio.run(run_scenario(deps, expected, run["exchanges"], **kw))


async def replay(paths: list[Path], context: str) -> tuple[dict, list[dict]]:
    """Score each recording against its scenario; returns (summary, rows)."""
    from evolv.chaos import expected as ground_truth
    from evolv.memory.checkpoints import open_checkpointer
    from evolv.runtime import Runtime

    by_id = {str(e["id"]): e for e in ground_truth()}
    rows: list[dict] = []
    for path in paths:
        run = load_run(path)
        want = by_id.get(str(run["scenario"]))
        if want is None:
            raise ValueError(f"{path}: scenario {run['scenario']!r} has no ground truth")
        rt = Runtime(context=context)
        rt._llm = RecordedModel(run["exchanges"])
        try:
            async with open_checkpointer(rt.settings.checkpoints_db) as saver:
                rt.checkpointer = saver
                _out, row = await run_scenario(rt, want, run["exchanges"])
        finally:
            await rt.close()
        rows.append({**row, "attempt": run.get("attempt", 1), "run": path.name})
    return summarize(rows), rows


def save(deps: Any, expected: dict, path: Path, exchanges: list[dict], attempt: int = 1) -> Path:
    return save_run(path, RecordedModel(exchanges).as_run(expected["id"], attempt))
