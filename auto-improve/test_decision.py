"""Offline checks for decision.py's local scans: python3 -I test_decision.py (no API calls)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import decision as d

# made up, and joined at run time so this file never holds an address the privacy scan blocks
FAKE_EMAIL = "jane.doe" + "@" + "corp-mail.net"

# privacy: local scan (made-up data only)
assert d._local_hits(f"mail {FAKE_EMAIL} now") == ["email address"]
assert d._local_hits("OPENAI_API_KEY=sk-proj-8fJ2kLm9QwErTyUiOp1234567890abcd") == [
    "API key or token"
]
assert d._local_hits(f"run {Path.home()}/repo/.venv/bin/python") == [
    "home path or account name"
]
assert not d._local_hits(
    "+@pytest.mark.parametrize\n@dataclass(frozen=True)\nask-for-review"
)
assert not d._local_hits(
    "bot <1+bot@users.noreply.github.com>, test@example.com, noreply@anthropic.com"
)
assert not d._local_hits("see ~/multi-agents/README.md")
assert (
    d.privacy(f"Reach me: {FAKE_EMAIL}")[0] == "blocked"
)  # local hit: no API call

# review-effort: docs/tests-only diffs never reach the API, quoted non-ASCII paths included
diff = 'diff --git "a/docs/zh-TW/\\346\\223\\215.md" "b/docs/zh-TW/\\346\\223\\215.md"\ndiff --git a/tests/test_x.py b/tests/test_x.py\n'
assert d.review_effort(diff)[0] == "medium"
assert d.review_effort("")[0] == "high"

# plan-effort: no issues / only [審查] issues never reach the API
assert d.plan_effort([])[0] == "high"
assert d.plan_effort([{"title": "[審查] x", "body": ""}])[0] == "medium"
print("test_decision OK")

# Decision 1/2 choice, per-model thresholds, task-effort (offline: _post is replaced, no key is read)
import os

sent = []


def fake_post(p):
    def post(body: dict) -> dict:
        sent.append(body)
        return {name: {"noul": p} for name in body["questions"]}

    return post


d._post = fake_post(0.9)
os.environ.pop("DECISION_MODEL", None)
assert d.task_effort("Rename one helper in utils.py and update its two callers.")[0] == "medium"
assert sent[-1]["model"] == "gemini-decision-1"
d._post = fake_post(0.5)
effort, reason = d.task_effort("Redesign the scheduler.")
assert effort == "high" and reason.startswith("Decision 1:")
sent.clear()
assert d.task_effort(f"mail {FAKE_EMAIL} the result") == (
    "high",
    "本機掃描命中（email address），未送出",
)
assert not sent  # a local hit never reaches Google
assert d.calibrated("decision-1") and not d.calibrated("decision-2")
os.environ["DECISION_MODEL"] = "decision-2"
try:
    d.task_effort("Rename one helper.")
    raise AssertionError("uncalibrated Decision 2 must not answer")
except KeyError:
    pass
d.THRESHOLDS["decision-2"] = dict(d.THRESHOLDS["decision-1"])  # pretend calibrated
d._post = fake_post(0.95)
effort, reason = d.task_effort("Rename one helper.")
assert sent[-1]["model"] == "gemini-decision-2" and reason.startswith("Decision 2:")
assert d.privacy("plain text")[1].startswith("Decision 1:")  # privacy always stays on Decision 1
assert sent[-1]["model"] == "gemini-decision-1"
os.environ["DECISION_MODEL"] = "decision-9"
try:
    d.task_effort("Rename one helper.")
    raise AssertionError("unknown Decision model must fail")
except ValueError:
    pass
os.environ.pop("DECISION_MODEL")
d.THRESHOLDS["decision-2"] = {}

# pick-ideas: best first, at most 2, floor 0.5, flagged candidates never sent
def scored_post(ps):
    def post(body: dict) -> dict:
        sent.append(body)
        return {f"idea_{k}": {"noul": p} for k, p in enumerate(ps)}

    return post


ideas = [{"title": f"t{n}", "body": "b"} for n in range(4)]
d._post = scored_post([0.6, 0.3, 0.9, 0.7])
picked, reason = d.pick_ideas(ideas)
assert picked == "2 3" and reason.startswith("Decision 1: #2 p=0.90")
d._post = scored_post([0.2, 0.4])
assert d.pick_ideas(ideas[:2])[0] == "none"
assert d.pick_ideas([]) == ("none", "no candidates")
sent.clear()
d._post = scored_post([0.9])
flagged = [{"title": "x", "body": f"mail {FAKE_EMAIL}"}, {"title": "ok", "body": "b"}]
assert d.pick_ideas(flagged)[0] == "1"  # index into the original list, not the sent one
assert "jane.doe" not in sent[-1]["input"] and "Idea 1" not in sent[-1]["input"]
assert "Maintainer decisions" in sent[-1]["input"]

# privacy: an answer that arrived but cannot be read reaches no verdict (CheckFailed, exit 2),
# unlike no key or no network (exit 3); long text is checked piece by piece, never cut short
def answering(reply):
    def post(body: dict) -> dict:
        sent.append(body)
        if isinstance(reply, Exception):
            raise reply
        return reply
    return post


for reply in ({"personal": {}}, {"personal": {"noul": "abc"}}, {"personal": None}, {"personal": {"noul": 1.5}},
              KeyError("answers"), ValueError("bad json")):
    d._post = answering(reply)
    try:
        d.privacy("plain text")
    except d.CheckFailed:
        pass
    else:
        raise AssertionError(f"{reply!r} must not count as a verdict")

sent.clear()
scores = iter([0.1, 0.6, 0.2])
d._post = lambda body: (sent.append(body), {"personal": {"noul": next(scores)}})[1]
long_text = "a" * (2 * d.MAX_DIFF_CHARS + 10)
verdict, reason = d.privacy(long_text)
assert verdict == "blocked" and "0.60" in reason, (verdict, reason)  # the worst piece decides
assert [len(b["input"]) for b in sent] == [d.MAX_DIFF_CHARS, d.MAX_DIFF_CHARS, 10]
sent.clear()
try:
    d.privacy("a" * (d.MAX_PRIVACY_CHUNKS * d.MAX_DIFF_CHARS + 1))
except d.CheckFailed:
    assert not sent, "too long: refused before anything is sent"
else:
    raise AssertionError("text beyond MAX_PRIVACY_CHUNKS must be refused")

# privacy: a local scan that cannot run exits 2, distinct from Decision unavailable (exit 3)
import subprocess
import tempfile


def run_privacy_with_patterns(bad: str | None, text: str) -> subprocess.CompletedProcess:
    with tempfile.TemporaryDirectory() as tmp:
        home = Path(tmp)
        if bad is not None:
            patterns = home / "keys" / "privacy-patterns.txt"
            patterns.parent.mkdir()
            if bad == "dir":
                patterns.mkdir()
            elif bad == "regex":
                patterns.write_text("(\n", encoding="utf-8")
            else:
                raise ValueError(f"unknown pattern mode: {bad}")
        env = {"PATH": os.environ.get("PATH", ""), "HOME": str(home)}
        return subprocess.run(
            [sys.executable, "-I", str(Path(__file__).parent / "decision.py"), "privacy"],
            input=text,
            text=True,
            capture_output=True,
            env=env,
            check=False,
        )


for bad in ("dir", "regex"):
    done = run_privacy_with_patterns(bad, "plain text")
    assert done.returncode == 2, (bad, done.returncode, done.stderr)
    assert done.stdout == ""
    assert "local scan failed" in done.stderr

done = run_privacy_with_patterns(None, "plain text")
assert done.returncode == 3, (done.returncode, done.stderr)
assert done.stdout == ""

print("decision: all checks passed")
