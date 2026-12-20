#!/usr/bin/env python3
"""Cheap closed-set decisions for improve.sh via Gemini Decision 1 or 2 (Decisions API).

plan-effort: read `gh issue list --json title,body` from stdin and print `medium` when
every open issue already states its cause and fix, else `high`, plus a reason line.
review-effort: read `git diff base...HEAD` from stdin and print `medium` for docs/tests-only
or clearly low-risk diffs, else `high`, plus a reason line.
privacy: read text about to be posted on a public repo and print `blocked` when a local
scan (emails, home path, ~/keys/privacy-patterns.txt) or Decision 1 finds personal data,
else `ok`, plus a reason line that never repeats the matched text. Always Decision 1.
task-effort: read a run's plan from stdin and print `medium` when it is a small,
well-defined change, else `high` (the per-stage settings page's "auto" effort). A plan the
local scan flags is never sent: `high`.
pick-ideas: read the coordinator's candidate features (JSON list of {title, body}) from
stdin and print the indices of up to 2 the maintainer most likely wants (or `none`), plus
a reason line with each candidate's probability. Candidates the local scan flags are never sent.
DECISION_MODEL=decision-1|decision-2 picks the model (default decision-1); a model without
calibrated thresholds in THRESHOLDS exits 3, so improve.sh keeps the stage's default.
Exit 3 when Decision 1 is unavailable (no key file, network or API error): improve.sh then
keeps its own rule, and for privacy gh-post publishes on the local scan alone, with a footer
on pull requests. Exit 2 when the privacy check reaches no verdict: the local scan cannot run
(e.g. an unreadable pattern file), Decision's answer cannot be read, or the text is longer
than MAX_PRIVACY_CHUNKS pieces: gh-post then refuses to publish. The key is read from ~/keys/gemini-decision.env and never printed.
"""

import json
import os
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


MODELS = {"decision-1": "gemini-decision-1", "decision-2": "gemini-decision-2"}


def _version() -> str:
    name = os.environ.get("DECISION_MODEL") or "decision-1"
    if name not in MODELS:
        raise ValueError(f"unknown DECISION_MODEL {name[:20]}")
    return name


def _label(name: str) -> str:
    return "Decision " + name.rsplit("-", 1)[-1]


def threshold(question: str, name: str) -> float:
    """KeyError when this model has no calibrated threshold (main() turns it into exit 3)."""
    return THRESHOLDS[name][question]


def calibrated(name: str) -> bool:
    return set(THRESHOLDS.get(name, {})) >= {"specified", "low_risk", "personal", "small_task"}


def ask(input_text: str, questions: dict, name: str | None = None) -> dict:
    model = MODELS[name or _version()]
    return _post({"model": model, "input": input_text, "questions": questions})


def _post(payload: dict) -> dict:
    key = KEY_FILE.read_text(encoding="utf-8").strip()
    request = urllib.request.Request(
        URL,
        data=json.dumps(payload).encode(),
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
    name = _version()
    minimum = threshold("specified", name)
    answers = ask(text, questions, name)
    probs = [float(answers[f"issue_{n}"]["noul"]) for n in range(len(others))]
    lowest = min(range(len(others)), key=probs.__getitem__)
    reason = f"{_label(name)}: lowest p(specified)={probs[lowest]:.2f} for '{others[lowest]['title'][:60]}'"
    return ("medium" if probs[lowest] >= minimum else "high"), reason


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
    name = _version()
    minimum = threshold("low_risk", name)
    answers = ask(
        diff[:MAX_DIFF_CHARS], {"low_risk": {"type": "noul", "instructions": LOW_RISK}}, name
    )
    p = float(answers["low_risk"]["noul"])
    effort = "medium" if p >= minimum else "high"
    return effort, f"{_label(name)}: p(low risk)={p:.2f} over {len(paths)} files"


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


class CheckFailed(Exception):
    """The privacy check reached no verdict (exit 2): gh-post must not publish."""


class LocalScanError(CheckFailed):
    """Raised when the local privacy scan itself could not run."""


MAX_PRIVACY_CHUNKS = 5  # Decision reads MAX_DIFF_CHARS at a time; longer text is refused, never partly checked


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
    try:
        if PATTERNS_FILE.exists():
            lines = PATTERNS_FILE.read_text(encoding="utf-8").splitlines()
            if any(p.strip() and re.search(p.strip(), text) for p in lines):
                hits.append(f"a pattern in {PATTERNS_FILE.name}")
    except (OSError, UnicodeDecodeError, re.error) as exc:
        raise LocalScanError(f"{PATTERNS_FILE.name}: {type(exc).__name__}") from exc
    return hits


def privacy(text: str) -> tuple[str, str]:
    """`blocked` when text about to go public carries personal data, else `ok`."""
    hits = _local_hits(text)
    if hits:
        return "blocked", "local scan: " + ", ".join(hits)
    if not text.strip():
        return "ok", "empty text"
    chunks = [text[i:i + MAX_DIFF_CHARS] for i in range(0, len(text), MAX_DIFF_CHARS)]
    if len(chunks) > MAX_PRIVACY_CHUNKS:
        raise CheckFailed(f"text too long for Decision ({len(text)} characters)")
    p = max(_personal(chunk) for chunk in chunks)
    return (
        "blocked" if p >= MIN_PERSONAL else "ok"
    ), f"Decision 1: p(personal data)={p:.2f}"


def _personal(chunk: str) -> float:
    """Decision 1's p(personal data). No key or no network stays OSError/URLError (exit 3, unavailable);
    an answer that arrived but cannot be read is CheckFailed (exit 2), so nothing is published on it."""
    try:
        answers = ask(
            chunk,
            {"personal": {"type": "noul", "instructions": PERSONAL}},
            "decision-1",  # not switchable: Decision 2 caught 7 of 16 made-up leaks at 0.3 (2026-12-18)
        )
        p = float(answers["personal"]["noul"])
    except (KeyError, TypeError, ValueError) as exc:
        raise CheckFailed(f"unreadable Decision answer ({type(exc).__name__})") from exc
    if not 0 <= p <= 1:
        raise CheckFailed("Decision answer out of range")
    return p


SMALL_TASK = (
    "Is this a small, well-defined change confined to one area, that an engineer "
    "could finish without design decisions?"
)
MIN_SMALL_TASK = 0.8  # until calibrated (plan Task 6), as strict as MIN_YES
MAX_PLAN_CHARS = 20_000
THRESHOLDS = {
    "decision-1": {
        "specified": MIN_YES,
        "low_risk": MIN_LOW_RISK,
        "personal": MIN_PERSONAL,
        "small_task": MIN_SMALL_TASK,
    },
    "decision-2": {},  # calibrate first: its scores run far lower than Decision 1's
}


def task_effort(plan: str) -> tuple[str, str]:
    """`medium` for a small, well-defined plan, else `high`; a plan the local scan flags stays here."""
    hits = _local_hits(plan)
    if hits:
        return "high", f"本機掃描命中（{', '.join(hits)}），未送出"
    if not plan.strip():
        return "high", "empty plan"
    name = _version()
    minimum = threshold("small_task", name)
    answers = ask(
        plan[:MAX_PLAN_CHARS], {"small": {"type": "noul", "instructions": SMALL_TASK}}, name
    )
    p = float(answers["small"]["noul"])
    return ("medium" if p >= minimum else "high"), f"{_label(name)}: p(small task)={p:.2f}"


IDEA_WANTED = (
    "Would this maintainer want this feature built, given their recorded decisions above? "
    "It should serve the product's users, fit the product's scope, and not repeat or "
    "contradict anything the maintainer has settled."
)
MAX_IDEAS_PICKED = 2
MIN_IDEA_P = 0.5  # ranking floor, not calibrated: the maintainer still approves each pick
OWNER_RULES = Path(__file__).parent / "notes" / "_owner.rules.md"


def pick_ideas(ideas: list) -> tuple[str, str]:
    """Indices of up to MAX_IDEAS_PICKED candidates, best first; `none` when nothing qualifies."""
    safe = [
        (n, i) for n, i in enumerate(ideas)
        if not _local_hits(f"{i['title']}\n{i.get('body') or ''}")
    ]
    if not safe:
        return "none", ("no candidate passed the local scan" if ideas else "no candidates")
    rules = OWNER_RULES.read_text(encoding="utf-8") if OWNER_RULES.exists() else "(none)"
    text = f"Maintainer decisions:\n{rules}\n\n" + "\n\n".join(
        f"### Idea {k}: {i['title']}\n{(i.get('body') or '')[:MAX_BODY_CHARS]}"
        for k, (_, i) in enumerate(safe)
    )
    questions = {
        f"idea_{k}": {"type": "noul", "instructions": f"About Idea {k} only. {IDEA_WANTED}"}
        for k in range(len(safe))
    }
    name = _version()
    answers = ask(text, questions, name)
    scored = sorted(
        ((float(answers[f"idea_{k}"]["noul"]), n) for k, (n, _) in enumerate(safe)), reverse=True
    )
    picked = [str(n) for p, n in scored if p >= MIN_IDEA_P][:MAX_IDEAS_PICKED]
    reason = f"{_label(name)}: " + ", ".join(f"#{n} p={p:.2f}" for p, n in scored)
    return (" ".join(picked) or "none"), reason


COMMANDS = {
    "pick-ideas": lambda: pick_ideas(json.load(sys.stdin)),  # the coordinator's IDEAS_JSON
    "plan-effort": lambda: plan_effort(json.load(sys.stdin)),  # gh issue list JSON
    "review-effort": lambda: review_effort(sys.stdin.read()),  # git diff base...HEAD
    "task-effort": lambda: task_effort(sys.stdin.read()),  # the run's PLAN
    "privacy": lambda: privacy(
        sys.stdin.read()
    ),  # text about to be posted on a public repo
}


def main() -> int:
    if len(sys.argv) != 2 or sys.argv[1] not in COMMANDS:
        print(
            "usage: decision.py plan-effort|review-effort|task-effort|privacy|pick-ideas < input",
            file=sys.stderr,
        )
        return 64
    try:
        answer, reason = COMMANDS[sys.argv[1]]()
    except LocalScanError:
        print("local scan failed", file=sys.stderr)
        return 2
    except CheckFailed as exc:
        print(f"privacy check failed: {exc}", file=sys.stderr)
        return 2
    except (OSError, urllib.error.URLError, KeyError, ValueError, TypeError) as exc:
        print(f"Decision unavailable ({type(exc).__name__})", file=sys.stderr)
        return 3
    print(answer)
    print(reason)
    return 0


if __name__ == "__main__":
    sys.exit(main())
