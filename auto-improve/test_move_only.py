"""Offline checks for move_only.py: python3 -I test_move_only.py."""

import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
from move_only import MAX_UNMATCHED_LINES, unmatched_lines

BODY = [f"    value_{i} = compute({i})" for i in range(40)]


def diff(deleted, added):
    return "\n".join(["--- a/state.py", "+++ b/state.py", "@@ -1 +1 @@", *("-" + x for x in deleted),
                      "--- a/calls.py", "+++ b/calls.py", "@@ -0,0 +1 @@", *("+" + x for x in added), ""])


def exits(text):
    return subprocess.run([sys.executable, "-I", str(HERE / "move_only.py")], input=text, text=True, check=False).returncode


# a block moved to a new module, re-indented, with its imports rewired: a move
moved = diff(["from a import b", *BODY], ["import a", *(x.strip() for x in BODY)])
assert unmatched_lines(moved) == 0 and exits(moved) == 0

# a few wiring lines on top of the move are allowed
wiring = diff(BODY, [*BODY, *(f"__all__ += ['f{i}']" for i in range(MAX_UNMATCHED_LINES))])
assert exits(wiring) == 0

# a changed line counts twice (old and new), and enough changes are a behaviour change
changed = diff(BODY, [x.replace("compute", "guess") for x in BODY])
assert unmatched_lines(changed) == 80 and exits(changed) == 1

# deleting code without adding it back is not a move either
dropped = diff(BODY, BODY[:10])
assert unmatched_lines(dropped) == 30 and exits(dropped) == 1

# file headers and context lines never count
assert unmatched_lines("--- a/x\n+++ b/x\n@@ -1 +1 @@\n same\n\n") == 0

print("move_only: all checks passed")
