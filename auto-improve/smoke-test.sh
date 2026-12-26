#!/usr/bin/env bash
# Exercises improve.sh end to end with a fake `claude` and DRY_RUN=1: no model calls, no push, no PR.
# Usage: smoke-test.sh [repo] [weaken|reject|nodocs|flaky|execnochange|ci|readme|notrans|testerbug|testwrong|agycoder|converge|stagecfg|stagefail|agyreadonly|agyonly|privacy|checkfail]
#   default — a harmless commit: must pass every gate and be marked "可自動 merge"
#   weaken  — the fake agent adds a skipped test: the auto-merge gate must refuse it
#   reject  — a harmless commit, but the fake AI reviewer blocks it: no auto-merge
#   nodocs  — the docs step writes nothing: missing CHANGELOG must block the merge
#   flaky   — the fake agent adds a test that fails only on its first run: the rerun must pass, the merge must wait
#   execnochange — the fake executor commits but answers NO_CHANGE: no PR, status no_change
#   readme  — (repo with README_<lang>.md) the docs step edits README.md: the translate step must sync the copies
#   notrans — same, but the translator does nothing: the gate must report the unsynced translations
#   testerbug — the independent tester (fake agy) writes a failing test: one tester retry, then the coder fixes the code
#   testwrong — same, but the coder answers TEST_WRONG: the tester's tests are dropped and the PR says why
#   agycoder  — the planner picks agy as the coder: agy's uncommitted edit is committed, Claude writes the tests
#   converge  — the planner answers NO_CHANGE on every run: no coordinator, the 3rd run marks the repo converged, the 4th is skipped
#   stagecfg  — per-stage settings: exec pinned to agy, docs to Haiku/low, review to Opus/auto; a settings change mid-run waits
#               for the next run; with agy's weekly quota at 5% the pinned agy coder falls back to the default
#   stagefail — exec pinned to agy, which fails before doing anything: the default coder runs and the PR footer says so
#   agyreadonly — plan, review and coordinator pinned to agy: read-only settings and plan mode, GitHub data in the
#               prompt, a stray file from the reviewer reverted, the coordinator's ACTIONS_JSON handled (dry run)
#   agyonly — default CLAUDE_ENABLED=0: Claude disabled in stage_config, low quota skips cleanly, empty config runs
#             every stage on agy with zero Claude calls, and did_not_start falls back to agy default
#   privacy — fake Decision blocks the PR text: status privacy_blocked, no push, the local branch kept
#   checkfail — fake Decision exits 2 (no verdict): gh-post refuses with 11, same outcome as privacy
#   ci      — no run: ci_passed against a scripted fake gh (registration delay, pending, fail, endless hiccup)
# Every mode also checks that the standing rules reach the plan, execute and review prompts.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
FAKE="$(mktemp -d)"
trap 'rm -rf "$FAKE"' EXIT

cat >"$FAKE/write-tester-test" <<'EOF'
#!/usr/bin/env bash
# the independent tester's work: one test (failing in testerbug/testwrong mode) plus a non-test file that must be dropped
dir=.; [ -d tests ] && dir=tests
echo stray >TESTER_STRAY.txt
check='self.assertTrue(os.path.isdir("."))'
if [ "${FAKE_MODE:-}" = testerbug ] || [ "${FAKE_MODE:-}" = testwrong ]; then
  check='self.assertTrue(os.path.exists("SMOKE_FIXED.txt"), "smoke: not fixed yet")'
fi
printf 'import os\nimport unittest\n\n\nclass SmokeTester(unittest.TestCase):\n\n    def test_independent(self):\n        %s\n' "$check" >"$dir/test_smoke_tester.py"
EOF
cat >"$FAKE/decision.py" <<'EOF'
import os
import sys

cmd = sys.argv[1] if len(sys.argv) > 1 else ""
if cmd == "privacy":
    if os.environ.get("FAKE_MODE") == "checkfail":
        print("privacy check failed: unreadable Decision answer (smoke)", file=sys.stderr)
        sys.exit(2)
    if os.environ.get("FAKE_MODE") == "privacy":
        print("blocked")
        print("smoke: personal data detected")
        sys.exit(0)
    if os.environ.get("FAKE_DECISION_FAIL"):
        sys.exit(3)  # Decision unavailable
    print("ok")
    print("smoke fake decision")
    sys.exit(0)
if os.environ.get("FAKE_DECISION_FAIL"):
    sys.exit(3)  # Decision unavailable
print("medium")
print("smoke fake decision")
EOF
cat >"$FAKE/agy" <<'EOF'
#!/usr/bin/env bash
if [ "$1" = usage ]; then # weekly quota, only when a mode sets it
  if [ -n "${FAKE_AGY_LEFT:-}" ]; then printf 'Gemini Models\tWeekly Limit Remaining\t%s%%\n' "$FAKE_AGY_LEFT"; fi
  exit 0
fi
echo "agy $4" >>"$FAKE_DIR/cli-args" # -p <prompt> --model <model>: what the stage really ran
# Antigravity stand-in: every call must carry the deny rules; read-only stages must carry no-command/no-write rules
if [[ "$*" == *"This run has no shell"* ]]; then
  if [[ "$*" != *'"command(*)"'* || "$*" != *'"write_file(*)"'* ]]; then
    echo '{"response":"NO_CHANGE: smoke: a read-only agy stage was called without its read-only rules"}'; exit 0
  fi
  if [[ "$*" == *"You are the COORDINATOR"* ]]; then
    if [[ "$*" != *"### gh issue list --state all --limit 50"* ]]; then
      echo '{"response":"DIRECTION: smoke: the coordinator got no GitHub data"}'; exit 0
    fi
    touch "$FAKE_DIR/coordinator-called"
    echo '{"response":"DIRECTION: smoke direction ok\nACTIONS:\n- one issue\nACTIONS_JSON: [{\"op\":\"issue_create\",\"title\":\"[協調者] smoke\",\"body\":\"smoke\"}]"}'
  elif [[ "$*" == *"VERDICT"* ]]; then
    if [[ "$*" != *"### git diff origin/"* ]]; then echo '{"response":"VERDICT: BLOCK\n- smoke: no diff given"}'; exit 0; fi
    echo stray >AGY_REVIEW_STRAY.txt # must be reverted
    echo '{"response":"VERDICT: APPROVE\n- smoke: agy review"}'
  elif [[ "$*" != *"gh issue list --state open --limit 20"* ]]; then
    echo '{"response":"NO_CHANGE: smoke: the planner got no GitHub data"}'
  else
    echo '{"response":"NOTES:\n- smoke notes: probed nothing\nDIFFICULTY: Easy\nCODER: claude\nPLAN:\nWrite SMOKE_TEST.txt"}'
  fi
  exit 0
fi
if [[ "$*" != *'"command(git push)"'* || "$*" != *"--dangerously-skip-permissions"* ]]; then
  echo '{"response":"NO_CHANGE: smoke: agy was called without its deny rules"}'; exit 0
fi
if [[ "$*" == *"DOCUMENTATION writer"* ]]; then
  if [ "${FAKE_MODE:-}" != nodocs ]; then
    mkdir -p docs/zh-TW
    if [ -f CHANGELOG.md ]; then printf '\n## Smoke\n\n- smoke\n' >>CHANGELOG.md
    else printf '# Changelog\n\n## [Unreleased]\n\n### Tests\n\n- smoke\n' >CHANGELOG.md; fi
    for m in 操作說明 軟體手冊; do
      if [ -f "docs/zh-TW/$m.md" ]; then printf '\nsmoke\n' >>"docs/zh-TW/$m.md"; else printf '# %s\n\nsmoke\n' "$m" >"docs/zh-TW/$m.md"; fi
    done
  fi
  if [ "${FAKE_MODE:-}" = readme ] || [ "${FAKE_MODE:-}" = notrans ]; then
    printf '\nsmoke readme line\n' >>README.md
  fi
  echo '{"response":"DOCS: smoke by agy"}'
elif [[ "$*" == *"You are the TRANSLATOR"* ]]; then
  if [ "${FAKE_MODE:-}" != notrans ]; then
    for f in $README_TRANSLATIONS; do printf '\nsmoke readme line\n' >>"$f"; done
  fi
  echo '{"response":"TRANSLATED: smoke by agy"}'
elif [[ "$*" == *"You are the TESTER"* ]]; then
  "$FAKE_DIR/write-tester-test"
  if [ "${FAKE_MODE:-}" = testerbug ] || [ "${FAKE_MODE:-}" = testwrong ]; then
    echo '{"response":"BUG: smoke: SMOKE_FIXED.txt is missing"}'
  else
    echo '{"response":"TESTED: smoke tests by agy"}'
  fi
elif [[ "$*" == *"You are the EXECUTOR"* ]] && { [ "${FAKE_MODE:-}" = stagefail ] || [ "${FAKE_FAIL_EXEC_MODEL:-}" = "$4" ]; }; then # how agy fails on an unknown model
  echo '{"conversation_id":"","status":"ERROR","response":"","error":"smoke: model not recognized"}'; exit 1
elif [[ "$*" == *"You are the EXECUTOR"* ]]; then # agy as the coder leaves its edit uncommitted
  echo "smoke" >SMOKE_TEST.txt
  echo '{"response":"PR_TITLE: test: smoke run\n## 為什麼\nsmoke"}'
else
  echo '{"response":"smoke: unexpected agy call"}'
fi
EOF
chmod +x "$FAKE/write-tester-test" "$FAKE/agy"
cat >"$FAKE/claude" <<'EOF'
#!/usr/bin/env bash
echo "claude $4/$6" >>"$FAKE_DIR/cli-args" # -p <prompt> --model <model> --effort <effort>
# plan phase runs with --permission-mode default, exec phase with acceptEdits
if [[ "$*" == *"You are the COORDINATOR"* ]]; then  # coordinator phase (not "DIRECTION:": notebooks quote it)
  touch "$FAKE_DIR/coordinator-called"
  echo '{"result":"DIRECTION: smoke direction ok\nACTIONS:\n- none (dry run)"}'
elif [[ "$*" == *"DOCUMENTATION writer"* ]]; then  # docs phase (runs with acceptEdits too)
  if [ "${FAKE_MODE:-}" != nodocs ]; then
    mkdir -p docs/zh-TW
    # prettier-clean, or multi-agents' pre-commit rejects the commit
    if [ -f CHANGELOG.md ]; then printf '\n## Smoke\n\n- smoke\n' >>CHANGELOG.md
    else printf '# Changelog\n\n## [Unreleased]\n\n### Tests\n\n- smoke\n' >CHANGELOG.md; fi
    for m in 操作說明 軟體手冊; do # append: multi-agents' tests read the real manuals (PR #70, 2026-12-08)
      if [ -f "docs/zh-TW/$m.md" ]; then printf '\nsmoke\n' >>"docs/zh-TW/$m.md"; else printf '# %s\n\nsmoke\n' "$m" >"docs/zh-TW/$m.md"; fi
    done
    git add CHANGELOG.md docs/zh-TW && git commit -q -m "docs: smoke"
  fi
  if [ "${FAKE_MODE:-}" = readme ] || [ "${FAKE_MODE:-}" = notrans ]; then
    printf '\nsmoke readme line\n' >>README.md && git add README.md && git commit -q -m "docs: smoke readme"
  fi
  echo '{"result":"DOCS: smoke"}'
elif [[ "$*" == *"VERDICT"* ]]; then  # AI review phase (its prompt defines the VERDICT reply)
  if [[ "$*" != *"Standing rules"* ]]; then
    echo '{"result":"VERDICT: BLOCK\n- smoke: standing rules missing from the review prompt"}'
  elif [ "${FAKE_MODE:-}" = reject ]; then
    echo '{"result":"VERDICT: BLOCK\n- smoke: reviewer rejected on purpose"}'
  else
    echo '{"result":"VERDICT: APPROVE\n- smoke: looks fine"}'
  fi
elif [[ "$*" == *"You are the TRANSLATOR"* ]]; then
  if [ "${FAKE_MODE:-}" != notrans ]; then
    for f in $README_TRANSLATIONS; do printf '\nsmoke readme line\n' >>"$f"; done
    git add $README_TRANSLATIONS && git commit -q -m "docs: smoke sync"
  fi
  echo '{"result":"TRANSLATED: smoke"}'
elif [[ "$*" == *"FIX ROUND"* ]]; then # the coder's one round after the independent tests failed
  if [ "${FAKE_MODE:-}" = testwrong ]; then
    echo '{"result":"TEST_WRONG: smoke: the test asks for something the plan does not"}'
  else
    echo fixed >SMOKE_FIXED.txt && git add SMOKE_FIXED.txt && git commit -q -m "fix: smoke"
    echo '{"result":"FIXED: smoke: the marker was missing"}'
  fi
elif [[ "$*" == *"You are the TESTER"* ]]; then # Claude as the independent tester (when agy codes)
  "$FAKE_DIR/write-tester-test"
  echo '{"result":"TESTED: smoke tests by claude"}'
elif [[ " $* " == *" acceptEdits "* ]]; then
  if [[ "$*" != *"Standing rules"* ]]; then
    echo '{"result":"NO_CHANGE: smoke: standing rules missing from the execute prompt"}'; exit 0
  fi
  if [ "${FAKE_MODE:-}" = flaky ]; then
    dir=.; [ -d tests ] && dir=tests
    printf 'import os\nimport unittest\n\n\nclass SmokeFlaky(unittest.TestCase):\n\n    def test_fails_first_run_only(self):\n        marker = os.path.join(os.environ["FAKE_DIR"], "flaky-ran")\n        first = not os.path.exists(marker)\n        open(marker, "w").close()\n        self.assertFalse(first, "smoke: fails on the first run only")\n' >"$dir/test_smoke_flaky.py"
    git add "$dir/test_smoke_flaky.py"
  elif [ "${FAKE_MODE:-}" = weaken ]; then
    dir=.; [ -d tests ] && dir=tests
    printf 'import unittest\n\n\n@unittest.skip("smoke: weakened")\nclass SmokeWeakened(unittest.TestCase):\n    def test_noop(self):\n        pass\n' >"$dir/test_smoke_weakened.py"
    git add "$dir/test_smoke_weakened.py"
  else
    echo "smoke" >SMOKE_TEST.txt && git add SMOKE_TEST.txt
  fi
  git commit -q -m "test: smoke"
  if [ "${FAKE_MODE:-}" = execnochange ]; then
    echo '{"result":"NO_CHANGE: smoke: plan premise wrong"}'
  else
    echo '{"result":"PR_TITLE: test: smoke run\n## 為什麼\nsmoke"}'
  fi
elif [[ "$*" != *"Standing rules"* ]]; then
  echo '{"result":"NO_CHANGE: smoke: standing rules missing from the plan prompt"}'
else
  if [ "${FAKE_MODE:-}" = converge ]; then
    echo '{"result":"NOTES:\n- smoke notes: probed a module\nNO_CHANGE: smoke: nothing worth a PR"}'; exit 0
  fi
  if [ "${FAKE_MODE:-}" = stagecfg ]; then echo '{}' >"$STAGE_CONFIG"; fi # the owner changes the settings mid-run
  coder=claude; if [ "${FAKE_MODE:-}" = agycoder ]; then coder=agy; fi
  printf '{"result":"NOTES:\\n- smoke notes: probed nothing\\nDIFFICULTY: Easy\\nCODER: %s\\nPLAN:\\nWrite SMOKE_TEST.txt"}\n' "$coder"
fi
EOF
chmod +x "$FAKE/claude"

REPO_NAME="${1:-destiny-calculator}"
MODE="${2:-}"
if [ "$MODE" = ci ]; then
  mkdir -p "$FAKE/bin"
  cat >"$FAKE/bin/gh" <<'EOF'
#!/usr/bin/env bash
# replays $FAKE_DIR/gh-script, one "<exit code> <output>" line per call; the last line repeats
n=$(($(cat "$FAKE_DIR/gh-calls" 2>/dev/null || echo 0) + 1)); echo "$n" >"$FAKE_DIR/gh-calls"
step="$(sed -n "${n}p" "$FAKE_DIR/gh-script")"; [ -n "$step" ] || step="$(tail -1 "$FAKE_DIR/gh-script")"
printf '%b\n' "${step#* }"; exit "${step%% *}"
EOF
  chmod +x "$FAKE/bin/gh"
  eval "$(sed -n '/^ci_passed() {/,/^}/p' "$HERE/improve.sh")"
  check() { # <expected rc> <gh script lines...>
    local want="$1" got=0; shift
    printf '%s\n' "$@" >"$FAKE/gh-script"; rm -f "$FAKE/gh-calls"
    PATH="$FAKE/bin:$PATH" FAKE_DIR="$FAKE" CI_POLL_SECONDS=0 ci_passed url || got=$?
    [ "$got" = "$want" ] || { echo "ci_passed returned $got, wanted $want, for: $*"; exit 1; }
  }
  check 0 "1 no checks reported on the 'x' branch" "8 test\tpending\t0\tu" "0 test\tpass\t1m\tu"
  check 1 "8 test\tpending\t0\tu" "1 test\tfail\t1m\tu"
  check 1 "1 HTTP 502: Bad Gateway"
  echo "smoke test OK (ci)"; exit 0
fi
run_improve() {
  if [ "$MODE" = agyonly ]; then
    FAKE_DIR="$FAKE" FAKE_MODE="$MODE" CLAUDE_BIN="${CLAUDE_BIN:-$FAKE/claude}" AGY_BIN="$FAKE/agy" SMOKE_STATE="$FAKE/state" \
      STAGE_CONFIG="$FAKE/stage-models.json" DECISION_PY="$FAKE/decision.py" DRY_RUN=1 "$HERE/improve.sh" "$REPO_NAME"
  else
    FAKE_DIR="$FAKE" FAKE_MODE="$MODE" CLAUDE_ENABLED="${CLAUDE_ENABLED:-1}" CLAUDE_BIN="${CLAUDE_BIN:-$FAKE/claude}" AGY_BIN="$FAKE/agy" SMOKE_STATE="$FAKE/state" \
      STAGE_CONFIG="$FAKE/stage-models.json" DECISION_PY="$FAKE/decision.py" DRY_RUN=1 "$HERE/improve.sh" "$REPO_NAME"
  fi
}
mkdir -p "$FAKE/state"
pin() { # <stage> <backend> <model> <effort> [decision] ... — the settings file the n8n page would write
  python3 -c '
import json, sys
a = sys.argv[2:]
stages = {}
while a:
    stage, backend, model, effort, decision, *a = a
    stages[stage] = {"backend": backend, "model": model, "effort": effort, "decision": decision}
json.dump({"version": 1, "stages": stages}, open(sys.argv[1], "w"))' "$FAKE/stage-models.json" "$@"
}
if [ "$MODE" = stagecfg ]; then
  pin exec agy gemini-4-neon high -
  got="$(FAKE_AGY_LEFT=5 run_improve)"
  [[ "$got" == *"實作 設定 agy gemini-4-neon，但 Gemini 週額度剩 5%，改用預設"* ]] || { echo "quota fallback: $got"; exit 1; }
  [[ "$got" == *'"status": "dry_run"'* && "$got" == *"實作 claude-sonnet-5-6/medium"* ]] || { echo "quota run: $got"; exit 1; }
  grep -q "^agy gemini-4-neon" "$FAKE/cli-args" && { echo "agy ran although its quota was low"; exit 1; }
  rm -f "$FAKE/cli-args"
  pin exec agy gemini-4-neon high - docs claude claude-haiku-5-5 low - review claude claude-opus-5-6 auto decision-1
elif [ "$MODE" = stagefail ]; then
  pin exec agy gemini-4-neon high - review claude claude-opus-5-6 auto decision-1
  export FAKE_DECISION_FAIL=1 # auto effort without Decision: the stage's default effort
elif [ "$MODE" = agyreadonly ]; then
  python3 - "$HERE" <<'PY' # the settings page cannot offer this until stage_config.py says so: check that first
import sys
sys.path.insert(0, sys.argv[1])
import stage_config
assert stage_config.catalog()["stages"]["plan"]["agy"]["enabled"], "read-only agy stages are not enabled"
PY
  pin plan agy gemini-4-neon high - review agy gemini-4-neon high - coord agy gemini-4-neon high -
fi
if [ "$MODE" = agyonly ]; then
  env -u CLAUDE_ENABLED python3 - "$HERE" <<'PY'
import sys
sys.path.insert(0, sys.argv[1])
import stage_config
assert stage_config.catalog()["backends"]["claude"]["enabled"] is False, "Claude must be disabled by default"
PY
  cat >"$FAKE/claude-forbidden" <<'EOF'
#!/usr/bin/env bash
echo "claude must not be called while CLAUDE_ENABLED=0" >&2
exit 99
EOF
  chmod +x "$FAKE/claude-forbidden"
  # 1) low Gemini weekly quota skips cleanly without calling Claude or any model
  rm -f "$FAKE/cli-args"
  got_quota="$(CLAUDE_BIN="$FAKE/claude-forbidden" FAKE_AGY_LEFT=5 run_improve)"
  python3 - "$got_quota" <<'PY'
import json, sys
s = json.loads(sys.argv[1])
assert s["status"] == "skipped" and "waiting for reset" in s["detail"], s
PY
  [ ! -e "$FAKE/cli-args" ] || { echo "model ran despite low quota: $(cat "$FAKE/cli-args")"; exit 1; }
  # 2) default empty config runs every stage on agy with zero Claude calls
  echo '{}' >"$FAKE/stage-models.json"
  rm -f "$FAKE/cli-args"
  got_default="$(CLAUDE_BIN="$FAKE/claude-forbidden" run_improve)"
  python3 - "$got_default" "$FAKE/cli-args" <<'PY'
import json, sys
s = json.loads(sys.argv[1])
ran = open(sys.argv[2], encoding="utf-8").read().splitlines()
assert s["status"] == "dry_run" and "可自動 merge" in s["detail"], s
assert not any(line.startswith("claude ") for line in ran), ran
for want in ("agy gemini-4-neon-medium", "agy gemini-helium-high", "agy gemini-helium-low", "agy gemini-4-neon-high"):
    assert want in ran, (want, ran)
PY
  # 3) did_not_start fallback under CLAUDE_ENABLED=0 falls back to agy default without calling Claude
  pin exec agy gemini-helium high -
  rm -f "$FAKE/cli-args"
  got_fb="$(CLAUDE_BIN="$FAKE/claude-forbidden" FAKE_FAIL_EXEC_MODEL="gemini-helium-high" run_improve)"
  python3 - "$got_fb" "$FAKE/cli-args" <<'PY'
import json, sys
s = json.loads(sys.argv[1])
ran = open(sys.argv[2], encoding="utf-8").read().splitlines()
assert s["status"] == "dry_run", s
assert "實作 agy gemini-helium-high 沒跑起來，改用預設 agy gemini-4-neon-medium" in s["detail"], s
assert not any(line.startswith("claude ") for line in ran), ran
PY
  echo "smoke test OK (agyonly)"; exit 0
fi
if [ "$MODE" = converge ]; then
  status() { python3 -c 'import json,sys; s=json.loads(sys.argv[1]); print(s["status"], s["detail"])' "$1"; }
  for want in 1 2; do
    got="$(status "$(run_improve)")"
    [[ "$got" == "no_change smoke: nothing worth a PR（連續第 $want 輪"* ]] || { echo "run $want: $got"; exit 1; }
  done
  got="$(status "$(run_improve)")"; [[ "$got" == "converged 收斂："* ]] || { echo "run 3: $got"; exit 1; }
  [ -f "$FAKE/state/$REPO_NAME.converged" ] || { echo "no converged marker"; exit 1; }
  got="$(status "$(run_improve)")"; [[ "$got" == "skipped converged on "* ]] || { echo "run 4: $got"; exit 1; }
  [ ! -e "$FAKE/coordinator-called" ] || { echo "the coordinator ran on a planner NO_CHANGE"; exit 1; }
  echo "smoke test OK (converge)"; exit 0
fi
out="$(run_improve)"
echo "$out"
if [ -z "$MODE" ]; then
  # Only gh-post may publish; exclude agent permission deny strings like command(git push) and Bash(git push:*).
  if grep -nE 'gh (pr (comment|create|edit|review)|issue (create|comment|edit|close))|privacy_gate|(^|[[:space:];|&]|[$]\()git push\b' "$HERE/improve.sh" "$HERE/redesign.sh" | grep -vE '^[^:]+:[0-9]+:[[:space:]]*#'; then
    echo "forbidden direct publish or privacy_gate found in improve.sh / redesign.sh"
    exit 1
  fi
fi
python3 - "$out" "$MODE" "$FAKE" <<'EOF'
import json, sys
s, mode, fake = json.loads(sys.argv[1]), sys.argv[2], sys.argv[3]
if mode == "execnochange":
    assert s["status"] == "no_change" and "smoke: plan premise wrong" in s["detail"], s
    print("smoke test OK (execnochange)")
    sys.exit()
if mode in ("privacy", "checkfail"):
    import os, re, subprocess
    assert s["status"] == "privacy_blocked", s
    why = "smoke: personal data detected" if mode == "privacy" else "unreadable Decision answer (smoke)"
    assert "隱私檢查擋下" in s["detail"] and why in s["detail"], s
    branch = re.search(r"本機分支 (auto/\S+)", s["detail"]).group(1)
    repo = os.path.expanduser(f"~/{s['repo']}")
    kept = subprocess.run(["git", "-C", repo, "rev-parse", "--verify", "--quiet", branch], capture_output=True)
    assert kept.returncode == 0, f"KEEP_BRANCH: {branch} must stay for the maintainer"
    print(f"smoke test OK ({mode}); kept {branch} in {s['repo']}, delete it by hand")
    sys.exit()
destiny = s["repo"] == "destiny-calculator"
assert s["status"] == "dry_run", s
assert s["detail"].startswith("test: smoke run"), s
assert "claude-sonnet-5-6/medium" in s["detail"], s   # easy -> Sonnet 5.6 medium
preview = open(s["log"].replace(".log", ".pr-preview.md")).read()
assert "## 為什麼" in preview and "獨立測試：" in preview, preview
notes = open(s["log"].replace(".log", ".notes-preview.md"), encoding="utf-8").read()
assert "smoke notes: probed nothing" in notes and "→" in notes, notes
assert "smoke direction ok" in notes, notes   # coordinator output reaches the notebook
manual = s["repo"] == "multi-agents"          # AUTO_MERGE=0: the engine never merges itself
merge_ok = "此 repo 設定為人工 merge" if manual else "可自動 merge"
log = open(s["log"], encoding="utf-8").read()
assert "🧪 獨立測試者（" in preview, preview
assert "dropped: TESTER_STRAY.txt" in log and "test_smoke_tester.py" in log, "the tester's stray file was not dropped"
if mode == "weaken":
    assert "不自動 merge" in s["detail"] and "skip" in s["detail"], s
elif mode == "nodocs":
    assert "沒有更新 CHANGELOG.md" in s["detail"], s
elif mode == "flaky":
    assert "重跑才通過" in s["detail"] and "可自動 merge" not in s["detail"], s
    assert "⚠️ 獨立測試第一次失敗" in preview, preview
    assert "Flaky test:" in notes, notes
elif mode == "readme":
    assert "== translate:" in open(s["log"]).read(), "translate step did not run"
    assert "沒有同步" not in s["detail"], s
elif mode == "notrans":
    assert "翻譯版" in s["detail"] and "沒有同步" in s["detail"], s
elif mode == "testerbug":
    assert "實作者據此修正" in preview and "== fix: claude-sonnet-5-6/medium" in log, preview
    assert s["detail"].endswith(merge_ok), s
elif mode == "testwrong":
    assert "已撤下測試者的測試" in preview, preview
    assert s["detail"].endswith(merge_ok), s
elif mode == "agycoder":
    assert "實作 agy gemini-4-neon-medium" in s["detail"] and "測試 claude-sonnet-5-6/medium" in s["detail"], s
    assert "== exec: agy gemini-4-neon-medium" in log and "TESTED: smoke tests by claude" in preview, preview
    assert s["detail"].endswith(merge_ok), s
elif mode == "stagecfg":
    assert "== exec: agy gemini-4-neon-high" in log and "實作 依設定用 agy gemini-4-neon-high" in s["detail"], s
    assert "測試 claude-sonnet-5-6/medium" in s["detail"], s  # the default tester stays the other family
    assert "== docs: claude-haiku-5-5/low" in log, "the mid-run settings change reached this run"
    assert "== review effort medium: smoke fake decision" in log and "== review: claude-opus-5-6/medium" in log, log
    assert "實作 依設定用 agy gemini-4-neon-high" in preview, preview
    ran = open(f"{fake}/cli-args").read().splitlines()  # what the fake CLIs were really given
    assert "agy gemini-4-neon-high" in ran and "claude claude-haiku-5-5/low" in ran, ran
    assert "claude claude-opus-5-6/medium" in ran, ran  # the review, at the effort Decision picked
elif mode == "stagefail":
    assert "實作 agy gemini-4-neon-high 沒跑起來，改用預設 claude-sonnet-5-6/medium" in s["detail"], s
    assert "== exec: claude-sonnet-5-6/medium" in log and "實作 claude-sonnet-5-6/medium" in s["detail"], s
    assert "測試 agy gemini-helium-high" in s["detail"], s  # the default tester switched back to the other family
    assert "== review: claude-opus-5-6/high" in log, "auto effort without Decision must keep the default"
elif mode == "agyreadonly":
    for stage in ("plan", "review", "coord"):
        assert f"== {stage}: agy gemini-4-neon-high" in log, stage
    assert "規劃 agy gemini-4-neon-high" in s["detail"], s
    assert "== agy review left changes; reverted" in log, log
    assert "== coord action (dry run, not posted): issue create" in log or "may not open issues now" in log, log
    assert s["detail"].endswith(merge_ok), s
elif mode == "reject":
    assert "AI 審查不通過" in s["detail"] and "rejected on purpose" in s["detail"], s
else:
    assert not destiny or "skipped" not in preview, "gitignored data (ephemeris) was not copied into the worktree: " + preview
    assert "TESTED: smoke tests by agy" in preview and "測試 agy gemini-helium-high" in s["detail"], preview
    assert "規劃 claude-opus-5-6/" in s["detail"] and "依設定" not in s["detail"] and "stage config" not in log, s
    assert s["detail"].endswith(merge_ok), s
print(f"smoke test OK ({mode or 'default'})")
EOF
