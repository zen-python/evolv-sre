"""Fail when the tree-wide pyright error count grows past a committed baseline.

The tree has pre-existing errors (mostly the TUI's optional session attributes). They
cannot all be fixed in one change, but they must not grow: each new error is a new
bug, and the baseline is the number we accept today.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

BASELINE = Path(__file__).resolve().parents[1] / "pyright-baseline.json"


def count(target: str, pythonpath: str) -> int:
    proc = subprocess.run(
        ["pyright", "--pythonpath", pythonpath, "--outputjson", target],
        capture_output=True,
        text=True,
        check=False,
    )
    try:
        return int(json.loads(proc.stdout)["summary"]["errorCount"])
    except (ValueError, KeyError):
        raise SystemExit(f"pyright produced no JSON: {proc.stderr[:300]}") from None


def check(current: int, baseline: int) -> int:
    if current > baseline:
        new = current - baseline
        print(f"pyright: {current} errors, baseline {baseline}: {new} new", file=sys.stderr)
        return 1
    if current < baseline:
        print(f"pyright: {current} errors, baseline {baseline}: lower it to {current}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--target", default="src")
    ap.add_argument("--pythonpath", default=".venv/bin/python")
    ap.add_argument("--update", action="store_true", help="write the current count as the baseline")
    args = ap.parse_args(argv)
    current = count(args.target, args.pythonpath)
    if args.update:
        BASELINE.write_text(json.dumps({"errors": current}, indent=2) + "\n")
        print(f"pyright baseline set to {current}")
        return 0
    baseline = json.loads(BASELINE.read_text())["errors"] if BASELINE.exists() else 0
    return check(current, baseline)


if __name__ == "__main__":
    sys.exit(main())
