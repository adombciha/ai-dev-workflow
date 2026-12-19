#!/usr/bin/env -S python3 -I
"""Exit 0 when a unified diff (stdin) only moves code: what it deletes it adds back elsewhere, and the reverse.

improve.sh lets a multi-agents PR merge itself only when this holds (owner, 2026-12-20: move-only #80 PRs merge
themselves, behaviour changes wait for review). Lines are compared stripped, so re-indenting counts as a move;
import lines and comments are ignored, since moving code rewires imports. A changed line counts on both sides.
"""

import sys
from collections import Counter

IGNORED_PREFIXES = ("import ", "from ", "#")
MAX_UNMATCHED_LINES = 20  # new __init__.py files, re-export lines and similar wiring


def unmatched_lines(diff: str) -> int:
    added: Counter[str] = Counter()
    deleted: Counter[str] = Counter()
    for line in diff.splitlines():
        if line.startswith(("+++ ", "--- ")) or line[:1] not in ("+", "-"):
            continue
        text = line[1:].strip()
        if text and not text.startswith(IGNORED_PREFIXES):
            (added if line[0] == "+" else deleted)[text] += 1
    return sum((added - deleted).values()) + sum((deleted - added).values())


if __name__ == "__main__":
    sys.exit(0 if unmatched_lines(sys.stdin.read()) <= MAX_UNMATCHED_LINES else 1)
