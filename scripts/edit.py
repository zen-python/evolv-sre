"""Apply an exact replacement, and fail loudly when it changes nothing.

The guardrail that never ran was lost to `str.replace` calls whose pattern no longer
matched: the file was written back unchanged and the work moved on. This helper makes
that impossible: it counts matches first, and refuses anything but an exact hit.

    python scripts/edit.py FILE --old OLD --new NEW [--count N]
"""

from __future__ import annotations

import argparse
import pathlib
import sys


def apply(path: pathlib.Path, old: str, new: str, count: int = 1) -> int:
    text = path.read_text()
    found = text.count(old)
    if found != count:
        raise SystemExit(
            f"{path}: expected {count} match(es) of the pattern, found {found}; nothing written"
        )
    path.write_text(text.replace(old, new))
    return found


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("file", type=pathlib.Path)
    ap.add_argument("--old", required=True)
    ap.add_argument("--new", required=True)
    ap.add_argument("--count", type=int, default=1)
    args = ap.parse_args(argv)
    n = apply(args.file, args.old, args.new, args.count)
    print(f"{args.file}: {n} replacement(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
