"""Evaluation harness: recorded runs replayed against ground truth (SPEC 15)."""

from evolv.eval.replay import RecordedModel, ReplayExhausted, load_run, save_run
from evolv.eval.scoring import score_run, summarize

__all__ = [
    "RecordedModel",
    "ReplayExhausted",
    "load_run",
    "save_run",
    "score_run",
    "summarize",
]
