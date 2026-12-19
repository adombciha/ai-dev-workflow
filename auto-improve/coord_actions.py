"""Post the GitHub actions an agy coordinator asked for: coord_actions.py <coord json_out>.

agy runs read-only (no shell, no writes), so the coordinator lists its actions on one line,
`ACTIONS_JSON: [...]`, and this script posts them through $GH_POST (privacy check first). The limits
the Claude coordinator gets from its tool allow-list are enforced here: new issues only when
COORD_CAN_OPEN=yes, at most 2, titled `[協調者]...`; close only `[協調者]` issues; nothing in a dry run.
"""

import json
import os
import subprocess
import sys

MAX_ACTIONS = 10
MAX_NEW_ISSUES = 2
MAX_TEXT = 20_000
PREFIX = "[協調者]"


def _actions(reply: str) -> list:
    for line in reversed(reply.splitlines()):
        if line.startswith("ACTIONS_JSON:"):
            try:
                found = json.loads(line.removeprefix("ACTIONS_JSON:").strip())
            except ValueError:
                return []
            return found[:MAX_ACTIONS] if isinstance(found, list) else []
    return []


def _text(action: dict, key: str) -> str | None:
    value = action.get(key)
    return value if isinstance(value, str) and value.strip() and len(value) <= MAX_TEXT else None


def _number(action: dict) -> str | None:
    value = action.get("number")
    return str(value) if isinstance(value, int) and not isinstance(value, bool) and value > 0 else None


def _is_coordinator_issue(number: str) -> bool:
    done = subprocess.run(["gh", "issue", "view", number, "--json", "title", "-q", ".title"],
                          capture_output=True, text=True, check=False)
    return done.returncode == 0 and done.stdout.strip().startswith(PREFIX)


def _command(action, created: int) -> tuple[list[str] | None, str]:
    """(gh arguments or None, why it was skipped)."""
    if not isinstance(action, dict):
        return None, "not an object"
    op, number = action.get("op"), _number(action)
    if op == "issue_create":
        title, body = _text(action, "title"), _text(action, "body")
        if os.environ.get("COORD_CAN_OPEN") != "yes":
            return None, "may not open issues now"
        if created >= MAX_NEW_ISSUES or not title or not body or not title.startswith(PREFIX):
            return None, "issue limit or bad title/body"
        return ["issue", "create", "--title", title, "--body", body], ""
    if op in ("issue_comment", "pr_comment") and number and _text(action, "body"):
        return [op.split("_")[0], "comment", number, "--body", action["body"]], ""
    if op == "issue_close" and number and _text(action, "comment"):
        return ["issue", "close", number, "--comment", action["comment"]], ""
    return None, "unknown or incomplete action"


def main(path: str) -> int:
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        reply = data.get("result") or data.get("response") or ""
    except (OSError, ValueError, AttributeError):
        reply = ""
    dry, created = os.environ.get("DRY_RUN") == "1", 0
    for action in _actions(reply):
        args, why = _command(action, created)
        if args is None:
            print(f"== coord action skipped: {why}")
            continue
        if dry:
            print(f"== coord action (dry run, not posted): {' '.join(args[:3])}")
            continue
        if args[:2] == ["issue", "close"] and not _is_coordinator_issue(args[2]):
            print(f"== coord action skipped: #{args[2]} is not a {PREFIX} issue")
            continue
        done = subprocess.run([os.environ["GH_POST"], *args], capture_output=True, text=True, check=False)
        print(f"== coord action {' '.join(args[:3])}: rc={done.returncode} {done.stderr.strip()[:200]}")
        created += args[:2] == ["issue", "create"] and done.returncode == 0
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]) if len(sys.argv) == 2 else 64)
