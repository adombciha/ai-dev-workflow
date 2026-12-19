"""Offline checks for decision.py's local scans: python3 -I test_decision.py (no API calls)."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import decision as d

# privacy: local scan (made-up data only)
assert d._local_hits("mail jane.doe@corp-mail.net now") == ["email address"]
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
    d.privacy("Reach me: jane.doe@corp-mail.net")[0] == "blocked"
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
assert d.task_effort("mail jane.doe@corp-mail.net the result") == (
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
flagged = [{"title": "x", "body": "mail jane.doe@corp-mail.net"}, {"title": "ok", "body": "b"}]
assert d.pick_ideas(flagged)[0] == "1"  # index into the original list, not the sent one
assert "jane.doe" not in sent[-1]["input"] and "Idea 1" not in sent[-1]["input"]
assert "Maintainer decisions" in sent[-1]["input"]
print("decision: all checks passed")
