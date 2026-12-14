#!/usr/bin/env python3
"""Cheap closed-set decisions for improve.sh via Gemini Decision 1 (Decisions API).

plan-effort: read `gh issue list --json title,body` from stdin and print `medium` when
every open issue already states its cause and fix, else `high`, plus a reason line.
review-effort: read `git diff base...HEAD` from stdin and print `medium` for docs/tests-only
or clearly low-risk diffs, else `high`, plus a reason line.
privacy: read text about to be posted on a public repo and print `blocked` when a local
scan (emails, home path, ~/keys/privacy-patterns.txt) or Decision 1 finds personal data,
else `ok`, plus a reason line that never repeats the matched text.
Exit 3 when Decision 1 is unavailable (no key file, API error): improve.sh then keeps
its own rule. The key is read from ~/keys/gemini-decision.env and never printed.
"""

import json
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

URL = "https://generativelanguage.googleapis.com/v1beta/decisions"
KEY_FILE = Path.home() / "keys" / "gemini-decision.env"
MIN_YES = 0.8  # every issue must look fully specified with at least this probability
MAX_BODY_CHARS = 4000
SPECIFIED = (
    "Does this issue already state both the concrete cause and the concrete fix, "
    "so a planner only needs to verify them and follow them, without investigating "
    "or designing anything itself?"
)


def ask(input_text: str, questions: dict) -> dict:
    key = KEY_FILE.read_text(encoding="utf-8").strip()
    body = json.dumps(
        {"model": "gemini-decision-1", "input": input_text, "questions": questions}
    ).encode()
    request = urllib.request.Request(
        URL,
        data=body,
        method="POST",
        headers={"Content-Type": "application/json", "x-goog-api-key": key},
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response)["answers"]


def plan_effort(issues: list) -> tuple[str, str]:
    """[審查] issues name cause and fix by convention; ask Decision 1 about the rest."""
    others = [i for i in issues if not i["title"].startswith("[審查]")]
    if not issues:
        return "high", "no open issues: the planner hunts for bugs"
    if not others:
        return "medium", "every open issue is a [審查] issue"
    text = "\n\n".join(
        f"### Issue {n}: {i['title']}\n{(i.get('body') or '')[:MAX_BODY_CHARS]}"
        for n, i in enumerate(others)
    )
    questions = {
        f"issue_{n}": {
            "type": "noul",
            "instructions": f"About Issue {n} only. {SPECIFIED}",
        }
        for n in range(len(others))
    }
    answers = ask(text, questions)
    probs = [float(answers[f"issue_{n}"]["noul"]) for n in range(len(others))]
    lowest = min(range(len(others)), key=probs.__getitem__)
    reason = f"Decision 1: lowest p(specified)={probs[lowest]:.2f} for '{others[lowest]['title'][:60]}'"
    return ("medium" if probs[lowest] >= MIN_YES else "high"), reason


LOW_RISK = (
    "Is this change low-risk: a behavior-preserving refactor, a wording or message "
    "change, or a small isolated addition covered by its own tests, that touches no "
    "security, credentials, data writes or deletion, concurrency, money or trading "
    "logic, and no build or merge automation?"
)
MIN_LOW_RISK = 0.9  # a weaker review must be clearly safe
MAX_DIFF_CHARS = 200_000


def _is_docs_or_tests(path: str) -> bool:
    name = path.rsplit("/", 1)[-1]
    return (
        path.endswith((".md", ".txt"))
        or path.startswith(("docs/", "tests/"))
        or name.startswith("test_")
        or name == "function_length_baseline.json"
    )


def review_effort(diff: str) -> tuple[str, str]:
    paths = re.findall(
        r'(?m)^diff --git "?a/(.+?)"? "?b/', diff
    )  # non-ASCII paths are quoted
    if not paths:
        return "high", "empty diff"
    if all(_is_docs_or_tests(p) for p in paths):
        return "medium", f"only docs/tests changed ({len(paths)} files)"
    answers = ask(
        diff[:MAX_DIFF_CHARS], {"low_risk": {"type": "noul", "instructions": LOW_RISK}}
    )
    p = float(answers["low_risk"]["noul"])
    effort = "medium" if p >= MIN_LOW_RISK else "high"
    return effort, f"Decision 1: p(low risk)={p:.2f} over {len(paths)} files"


PERSONAL = (
    "Does this text expose personal data about a real, identifiable private person: "
    "an email address, phone number, street address, government or account ID, a "
    "password or API key, or a real person's birth date and time tied to them? "
    "Clearly made-up test fixtures, example values, and public project, library or "
    "company names do not count."
)
# calibrated 2026-12-14: 12 merged public PRs scored <= 0.06; made-up birth data, phone,
# address and key scored 0.37-0.87 — 0.9 missed all of them
MIN_PERSONAL = 0.3
# local part starts with a letter or digit: `+@pytest.mark.parametrize` in a diff is not an email
EMAIL = re.compile(
    r"(?<![\w.+-])[A-Za-z0-9][\w.+-]*@[\w-]+(?:\.[\w-]+)*\.[A-Za-z]{2,}\b"
)
SAFE_EMAIL = re.compile(
    r"@(?:users\.noreply\.github\.com|example\.(?:com|org|net))$|^noreply@",
    re.IGNORECASE,
)
SECRET = re.compile(
    r"\b(?:sk-[\w-]{20,}|gh[pousr]_\w{30,}|AKIA[0-9A-Z]{16}|AIza[\w-]{35}|AQ\.[\w-]{20,})"
)
PATTERNS_FILE = (
    Path.home() / "keys" / "privacy-patterns.txt"
)  # owner's own regexes, one per line


def _local_hits(text: str) -> list[str]:
    """Deterministic scan; names what matched, never the matched text (reasons reach logs)."""
    home = Path.home()
    hits = []
    if any(not SAFE_EMAIL.search(m) for m in EMAIL.findall(text)):
        hits.append("email address")
    if SECRET.search(text):
        hits.append("API key or token")
    if str(home) in text or re.search(rf"\b{re.escape(home.name)}\b", text):
        hits.append("home path or account name")
    if PATTERNS_FILE.exists():
        lines = PATTERNS_FILE.read_text(encoding="utf-8").splitlines()
        if any(p.strip() and re.search(p.strip(), text) for p in lines):
            hits.append(f"a pattern in {PATTERNS_FILE.name}")
    return hits


def privacy(text: str) -> tuple[str, str]:
    """`blocked` when text about to go public carries personal data, else `ok`."""
    hits = _local_hits(text)
    if hits:
        return "blocked", "local scan: " + ", ".join(hits)
    if not text.strip():
        return "ok", "empty text"
    answers = ask(
        text[:MAX_DIFF_CHARS], {"personal": {"type": "noul", "instructions": PERSONAL}}
    )
    p = float(answers["personal"]["noul"])
    return (
        "blocked" if p >= MIN_PERSONAL else "ok"
    ), f"Decision 1: p(personal data)={p:.2f}"


COMMANDS = {
    "plan-effort": lambda: plan_effort(json.load(sys.stdin)),  # gh issue list JSON
    "review-effort": lambda: review_effort(sys.stdin.read()),  # git diff base...HEAD
    "privacy": lambda: privacy(
        sys.stdin.read()
    ),  # text about to be posted on a public repo
}


def main() -> int:
    if len(sys.argv) != 2 or sys.argv[1] not in COMMANDS:
        print(
            "usage: decision.py plan-effort|review-effort|privacy < input",
            file=sys.stderr,
        )
        return 64
    try:
        answer, reason = COMMANDS[sys.argv[1]]()
    except (OSError, urllib.error.URLError, KeyError, ValueError, TypeError) as exc:
        print(f"Decision 1 unavailable ({type(exc).__name__})", file=sys.stderr)
        return 3
    print(answer)
    print(reason)
    return 0


if __name__ == "__main__":
    sys.exit(main())
