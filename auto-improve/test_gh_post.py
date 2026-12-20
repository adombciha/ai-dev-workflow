"""Offline checks for gh-post: python3 -I test_gh_post.py (fake gh, fake decision, scratch git)."""

import json
import os
import subprocess
import tempfile
from pathlib import Path

HERE = Path(__file__).parent
GH_POST = HERE / "gh-post"
FOOTER_LINE = "隱私檢查：這次沒有 Decision 複查，只做了本機掃描。"
UNAVAILABLE_STDERR = "gh-post: Decision unavailable; local scan only"

FAKE_GH = """#!/usr/bin/env python3
import json
import os
import sys
from pathlib import Path

log_file = Path(os.environ["FAKE_GH_LOG"])
with log_file.open("a", encoding="utf-8") as fh:
    fh.write(json.dumps(sys.argv[1:], ensure_ascii=False) + "\\n")

script_file = Path(os.environ["FAKE_GH_SCRIPT"])
steps = script_file.read_text(encoding="utf-8").splitlines()
calls_file = Path(os.environ["FAKE_GH_CALLS"])
idx = int(calls_file.read_text(encoding="utf-8")) if calls_file.exists() else 0
calls_file.write_text(str(idx + 1), encoding="utf-8")

step = steps[idx] if idx < len(steps) else (steps[-1] if steps else "0 ")
code_str, _, out = step.partition(" ")
code = int(code_str)
if out:
    if code == 0:
        print(out)
    else:
        print(out, file=sys.stderr)
sys.exit(code)
"""

FAKE_DECISION = """import os
import sys
from pathlib import Path

Path(os.environ["FAKE_DECISION_CALLED"]).write_text("1", encoding="utf-8")
text = sys.stdin.read()
Path(os.environ["FAKE_DECISION_INPUT"]).write_text(text, encoding="utf-8")
out = os.environ.get("FAKE_DECISION_OUT", "")
err = os.environ.get("FAKE_DECISION_ERR", "")
if out:
    sys.stdout.write(out)
if err:
    sys.stderr.write(err)
sys.exit(int(os.environ.get("FAKE_DECISION_RC", "0")))
"""


def _git(cwd: Path, *args: str) -> subprocess.CompletedProcess:
    env = {
        "PATH": os.environ["PATH"],
        "HOME": str(cwd),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": "/dev/null",
    }
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )


class Harness:
    """Isolated scratch git repo, bare origin, temp HOME, fake gh on PATH, fake DECISION_PY."""

    def __init__(self, root: Path):
        self.root = root
        self.home = root / "home"
        self.home.mkdir()
        self.bin_dir = root / "bin"
        self.bin_dir.mkdir()
        self.fake_gh = self.bin_dir / "gh"
        self.fake_gh.write_text(FAKE_GH, encoding="utf-8")
        self.fake_gh.chmod(0o755)
        self.fake_decision = root / "fake_decision.py"
        self.fake_decision.write_text(FAKE_DECISION, encoding="utf-8")

        self.gh_log = root / "gh-log.jsonl"
        self.gh_script = root / "gh-script.txt"
        self.gh_calls_file = root / "gh-calls.txt"
        self.decision_called_file = root / "decision-called"
        self.decision_input_file = root / "decision-input.txt"

        self.origin = root / "origin.git"
        self.repo = root / "repo"
        self._init_repos()

    def _init_repos(self) -> None:
        self.origin.mkdir()
        _git(self.origin, "init", "--bare", "--initial-branch=master")
        self.repo.mkdir()
        _git(self.repo, "init", "--initial-branch=master")
        _git(self.repo, "config", "user.name", "Test Bot")
        _git(self.repo, "config", "user.email", "test@example.com")
        _git(self.repo, "remote", "add", "origin", str(self.origin))
        (self.repo / "app.txt").write_text("base context sentinel\nremoved line sentinel\n", encoding="utf-8")
        _git(self.repo, "add", "app.txt")
        _git(self.repo, "commit", "-m", "chore: initial commit")
        _git(self.repo, "push", "-u", "origin", "master")

        _git(self.repo, "checkout", "-b", "b")
        (self.repo / "app.txt").write_text("base context sentinel\nadded diff sentinel\n", encoding="utf-8")
        _git(self.repo, "add", "app.txt")
        _git(self.repo, "commit", "-m", "feat: unique commit sentinel")

    def run(
        self,
        args: list[str],
        *,
        decision_rc: int = 0,
        decision_out: str = "ok\nDecision 1: p(personal data)=0.01\n",
        decision_err: str = "",
        gh_steps: list[str] | None = None,
        extra_env: dict[str, str | None] | None = None,
    ) -> subprocess.CompletedProcess:
        for path in (self.gh_log, self.gh_calls_file, self.decision_called_file, self.decision_input_file):
            path.unlink(missing_ok=True)
        self.gh_script.write_text("\n".join(gh_steps or ["0 "]) + "\n", encoding="utf-8")

        env: dict[str, str] = {
            "PATH": f"{self.bin_dir}:{os.environ['PATH']}",
            "HOME": str(self.home),
            "DECISION_PY": str(self.fake_decision),
            "FAKE_GH_LOG": str(self.gh_log),
            "FAKE_GH_SCRIPT": str(self.gh_script),
            "FAKE_GH_CALLS": str(self.gh_calls_file),
            "FAKE_DECISION_CALLED": str(self.decision_called_file),
            "FAKE_DECISION_INPUT": str(self.decision_input_file),
            "FAKE_DECISION_RC": str(decision_rc),
            "FAKE_DECISION_OUT": decision_out,
            "FAKE_DECISION_ERR": decision_err,
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_CONFIG_GLOBAL": "/dev/null",
        }
        if extra_env:
            for k, v in extra_env.items():
                if v is None:
                    env.pop(k, None)
                else:
                    env[k] = v

        return subprocess.run(
            [str(GH_POST), *args],
            cwd=self.repo,
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )

    def gh_invocations(self) -> list[list[str]]:
        if not self.gh_log.exists():
            return []
        return [json.loads(line) for line in self.gh_log.read_text(encoding="utf-8").splitlines()]

    def decision_called(self) -> bool:
        return self.decision_called_file.exists()

    def decision_input(self) -> str:
        return self.decision_input_file.read_text(encoding="utf-8") if self.decision_input_file.exists() else ""

    def origin_has_branch(self, branch: str) -> bool:
        res = subprocess.run(
            ["git", "--git-dir", str(self.origin), "rev-parse", "--verify", f"refs/heads/{branch}"],
            capture_output=True,
            text=True,
            check=False,
        )
        return res.returncode == 0


def test_issue_comment_rewrites_home_and_allows_ok() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        h = Harness(Path(tmp))
        body = f"hi {h.home}/x"
        done = h.run(["issue", "comment", "5", "--body", body])
        assert done.returncode == 0, done.stderr
        assert h.decision_called()
        # The scan must see the rewritten path, not the real HOME path.
        assert "hi ~/x" in h.decision_input()
        assert str(h.home) not in h.decision_input()
        calls = h.gh_invocations()
        assert calls == [["issue", "comment", "5", "--body", "hi ~/x"]], calls


def test_issue_comment_blocked_by_decision() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        h = Harness(Path(tmp))
        done = h.run(
            ["issue", "comment", "5", "--body", f"hi {h.home}/x"],
            decision_rc=0,
            decision_out="blocked\nfound personal phone\n",
        )
        assert done.returncode == 10, (done.returncode, done.stderr)
        assert not h.gh_invocations()
        assert "found personal phone" in done.stderr


def test_issue_comment_decision_exit_2_and_3() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        h = Harness(Path(tmp))
        done2 = h.run(
            ["issue", "comment", "5", "--body", "hello"],
            decision_rc=2,
            decision_out="",
            decision_err="local scan failed\n",
        )
        assert done2.returncode == 11, (done2.returncode, done2.stderr)
        assert not h.gh_invocations()

        done3 = h.run(
            ["issue", "comment", "5", "--body", "hello"],
            decision_rc=3,
            decision_out="",
            decision_err="Decision unavailable\n",
        )
        assert done3.returncode == 0, (done3.returncode, done3.stderr)
        assert UNAVAILABLE_STDERR in done3.stderr
        assert h.gh_invocations() == [["issue", "comment", "5", "--body", "hello"]]


def test_private_repo_skips_decision() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        h = Harness(Path(tmp))
        done = h.run(
            ["issue", "comment", "5", "--body", f"see {h.home}/secret"],
            extra_env={"PUBLIC_REPO": "0"},
        )
        assert done.returncode == 0, done.stderr
        assert not h.decision_called()
        assert h.gh_invocations() == [["issue", "comment", "5", "--body", "see ~/secret"]]
        for repo in (["-R", "owner/public"], ["--repo=owner/public"], ["-Rowner/public"]):
            h.decision_called_file.unlink(missing_ok=True)
            h.run(["issue", "create", *repo, "--title", "t", "--body", "b"], extra_env={"PUBLIC_REPO": "0"})
            assert h.decision_called(), f"{repo} may name a public repo: it is checked"


def test_body_file_refused() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        h = Harness(Path(tmp))
        for bad_args in (
            ["issue", "comment", "5", "--body-file", "x"],
            ["issue", "comment", "5", "--body-file=x"],
            ["issue", "comment", "5", "-F", "x"],
            ["issue", "comment", "5", "-Fx"],  # attached: gh reads file x
            ["issue", "create", "--title", "t", "-T", "bug"],
            ["issue", "create", "--title", "t", "--template=bug"],
            ["issue", "comment", "5", "-e"],
            ["issue", "comment", "5", "--editor"],
            ["issue", "create", "-w"],
            ["pr", "create", "--base", "main", "--head", "b", "--web"],
            ["pr", "create", "--base", "main", "--head", "b", "-bTEXT"],  # attached body: not parsed
            ["pr", "create", "-Bmain", "--head", "b", "--body", "x"],
        ):
            done = h.run(bad_args)
            assert done.returncode == 64, (bad_args, done.returncode, done.stderr)
            assert not h.decision_called()
            assert not h.gh_invocations()


def test_pr_create_happy_path_scans_commits_and_diff() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        h = Harness(Path(tmp))
        done = h.run(
            ["pr", "create", "--base", "master", "--head", "b", "--title", "t", "--body", "x"],
            gh_steps=["0 u/1"],
        )
        assert done.returncode == 0, (done.returncode, done.stderr)
        assert done.stdout.strip() == "u/1", repr(done.stdout)
        assert h.origin_has_branch("b")
        scanned = h.decision_input()
        assert "feat: unique commit sentinel" in scanned, scanned
        assert "added diff sentinel" in scanned, scanned
        assert "app.txt" in scanned, scanned  # new file paths are published too
        # already public on the base branch: context, deleted lines and hunk headers are not re-checked
        assert "base context sentinel" not in scanned, scanned
        assert "removed line sentinel" not in scanned, scanned
        assert h.gh_invocations() == [
            ["pr", "create", "--base", "master", "--head", "b", "--title", "t", "--body", "x"]
        ]


def test_pr_create_decision_unavailable_appends_footer() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        h = Harness(Path(tmp))
        done = h.run(
            ["pr", "create", "--base", "master", "--head", "b", "--title", "t", "--body", "x"],
            decision_rc=3,
            decision_out="",
            gh_steps=["0 u/1"],
        )
        assert done.returncode == 0, (done.returncode, done.stderr)
        assert done.stdout.strip() == "u/1"
        assert h.origin_has_branch("b")
        calls = h.gh_invocations()
        assert len(calls) == 1
        body_idx = calls[0].index("--body") + 1
        body_sent = calls[0][body_idx]
        assert "---\n" + FOOTER_LINE in body_sent, repr(body_sent)
        assert body_sent.endswith(FOOTER_LINE), repr(body_sent)


def test_pr_create_blocked_does_not_push() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        h = Harness(Path(tmp))
        done = h.run(
            ["pr", "create", "--base", "master", "--head", "b", "--title", "t", "--body", "x"],
            decision_rc=0,
            decision_out="blocked\nlocal scan: email address\n",
            gh_steps=["0 u/1"],
        )
        assert done.returncode == 10, (done.returncode, done.stderr)
        assert done.stdout == ""
        assert "local scan: email address" in done.stderr
        assert not h.origin_has_branch("b")
        assert not h.gh_invocations()


def test_pr_create_decision_exit_2_does_not_push() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        h = Harness(Path(tmp))
        done = h.run(
            ["pr", "create", "--base", "master", "--head", "b", "--title", "t", "--body", "x"],
            decision_rc=2,
            decision_out="",
            decision_err="local scan failed\n",
            gh_steps=["0 u/1"],
        )
        assert done.returncode == 11, (done.returncode, done.stderr)
        assert done.stdout == ""
        assert not h.origin_has_branch("b")
        assert not h.gh_invocations()


def test_pr_create_retries() -> None:
    cases = [
        (["0 u/1"], "u/1", 1, True),
        (["1 refused", "0 ", "0 u/2"], "u/2", 3, True),
        (["1 timeout", "0 u/3"], "u/3", 2, True),
        (
            ["1 refused", "0 ", "1 refused", "0 ", "1 refused", "0 ", "1 refused", "0 "],
            "",
            8,
            False,
        ),
    ]
    for steps, want_url, want_calls, want_ok in cases:
        with tempfile.TemporaryDirectory() as tmp:
            h = Harness(Path(tmp))
            done = h.run(
                ["pr", "create", "--base", "master", "--head", "b", "--title", "t", "--body", "x"],
                gh_steps=steps,
                extra_env={"PR_RETRY_SECONDS": "0"},
            )
            if want_ok:
                assert done.returncode == 0, (steps, done.returncode, done.stderr)
                assert done.stdout.strip() == want_url, (steps, done.stdout)
            else:
                assert done.returncode != 0, (steps, done.returncode)
                assert done.stdout == "", (steps, done.stdout)
            calls = h.gh_invocations()
            assert len(calls) == want_calls, (steps, len(calls), calls)


def test_pr_create_rerun_existing_remote_branch() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        h = Harness(Path(tmp))
        # Pre-push branch b to simulate a re-run where the branch and PR already exist.
        _git(h.repo, "push", "-u", "origin", "b")
        done = h.run(
            ["pr", "create", "--base", "master", "--head", "b", "--title", "t", "--body", "x"],
            gh_steps=["1 already exists", "0 u/existing"],
            extra_env={"PR_RETRY_SECONDS": "0"},
        )
        assert done.returncode == 0, (done.returncode, done.stderr)
        assert done.stdout.strip() == "u/existing"
        calls = h.gh_invocations()
        assert len(calls) == 2
        assert calls[1] == ["pr", "list", "--head", "b", "--json", "url", "-q", ".[0].url"]


def test_pr_create_requires_base_and_head() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        h = Harness(Path(tmp))
        for bad in (
            ["pr", "create", "--head", "b", "--title", "t", "--body", "x"],
            ["pr", "create", "--base", "master", "--title", "t", "--body", "x"],
        ):
            done = h.run(bad)
            assert done.returncode == 64, (bad, done.returncode, done.stderr)
            assert not h.origin_has_branch("b")
            assert not h.gh_invocations()


def test_dry_run_checks_and_publishes_nothing() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        h = Harness(Path(tmp))
        done = h.run(
            ["pr", "create", "--base", "master", "--head", "b", "--title", "t", "--body", "x"],
            extra_env={"DRY_RUN": "1"},
        )
        assert done.returncode == 0, (done.returncode, done.stderr)
        assert done.stdout == "", repr(done.stdout)
        assert h.decision_called()
        assert not h.origin_has_branch("b")
        assert not h.gh_invocations()

        blocked = h.run(
            ["pr", "create", "--base", "master", "--head", "b", "--title", "t", "--body", "x"],
            decision_rc=0,
            decision_out="blocked\ncontains secret\n",
            extra_env={"DRY_RUN": "1"},
        )
        assert blocked.returncode == 10, (blocked.returncode, blocked.stderr)
        assert blocked.stdout == ""
        assert "contains secret" in blocked.stderr
        assert not h.origin_has_branch("b")
        assert not h.gh_invocations()

        comment = h.run(
            ["issue", "comment", "5", "--body", "hello"],
            extra_env={"DRY_RUN": "1"},
        )
        assert comment.returncode == 0, (comment.returncode, comment.stderr)
        assert comment.stdout == ""
        assert h.decision_called()
        assert not h.gh_invocations()


def test_git_push_failure_and_gh_exit_propagation() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        h = Harness(Path(tmp))
        # Reject pushes on the bare origin with a pre-receive hook.
        hook = h.origin / "hooks" / "pre-receive"
        hook.write_text("#!/bin/sh\necho 'rejected by hook' >&2\nexit 1\n", encoding="utf-8")
        hook.chmod(0o755)
        done = h.run(
            ["pr", "create", "--base", "master", "--head", "b", "--title", "t", "--body", "x"],
            gh_steps=["0 u/1"],
        )
        assert done.returncode != 0
        assert done.returncode not in (10, 11, 64), done.returncode
        assert done.stdout == ""
        assert not h.gh_invocations()

        # Non-pr-create propagates gh's own exit code.
        gh_fail = h.run(["issue", "comment", "5", "--body", "hi"], gh_steps=["4 auth error"])
        assert gh_fail.returncode == 4, (gh_fail.returncode, gh_fail.stderr)


def test_pr_create_equals_flags_and_missing_base_ref() -> None:
    with tempfile.TemporaryDirectory() as tmp:
        h = Harness(Path(tmp))
        bad_ref = h.run(
            ["pr", "create", "--base=nonexistent", "--head=b", "--title=t", "--body=x"],
            gh_steps=["0 u/1"],
        )
        assert bad_ref.returncode == 11, (bad_ref.returncode, bad_ref.stderr)
        assert not h.origin_has_branch("b")
        assert not h.gh_invocations()

        done = h.run(
            ["pr", "create", "--base=master", "--head=b", "--title=t", f"--body=hi {h.home}/p"],
            decision_rc=3,
            decision_out="",
            gh_steps=["0 u/eq"],
        )
        assert done.returncode == 0, (done.returncode, done.stderr)
        assert done.stdout.strip() == "u/eq"
        calls = h.gh_invocations()
        assert len(calls) == 1
        body_arg = next(a for a in calls[0] if a.startswith("--body="))
        assert body_arg.startswith("--body=hi ~/p\n\n---\n"), repr(body_arg)
        assert body_arg.endswith(FOOTER_LINE), repr(body_arg)


def main() -> None:
    test_issue_comment_rewrites_home_and_allows_ok()
    test_issue_comment_blocked_by_decision()
    test_issue_comment_decision_exit_2_and_3()
    test_private_repo_skips_decision()
    test_body_file_refused()
    test_pr_create_happy_path_scans_commits_and_diff()
    test_pr_create_decision_unavailable_appends_footer()
    test_pr_create_blocked_does_not_push()
    test_pr_create_decision_exit_2_does_not_push()
    test_pr_create_retries()
    test_pr_create_rerun_existing_remote_branch()
    test_pr_create_requires_base_and_head()
    test_dry_run_checks_and_publishes_nothing()
    test_git_push_failure_and_gh_exit_propagation()
    test_pr_create_equals_flags_and_missing_base_ref()
    print("gh-post: all checks passed")


if __name__ == "__main__":
    main()
