"""The date the operator last verified the price override against the provider."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

FILENAME = "price-checked"


def store_price_checked(home: Path, date: str) -> str:
    """Validate and store YYYY-MM-DD. Never called automatically: only by the flag."""
    try:
        parsed = datetime.strptime(date, "%Y-%m-%d")
    except ValueError as exc:
        raise ValueError(f"--price-checked expects YYYY-MM-DD, got {date!r}") from exc
    path = Path(home) / FILENAME
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(parsed.strftime("%Y-%m-%d") + "\n")
    return parsed.strftime("%Y-%m-%d")


def read_price_checked(home: Path) -> str | None:
    path = Path(home) / FILENAME
    return path.read_text().strip() if path.exists() else None
