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
