#!/usr/bin/env bash
# Where is auto-improve right now? Latest run per repo (phases + test results), what is running,
# and the live agent's last actions. Usage: ~/workflow/auto-improve/status.sh
HERE="$(cd "$(dirname "$0")" && pwd)"
LOGS="$HERE/logs"
if [ -e "$HERE/PAUSE" ]; then echo "⏸  已暫停 — rm $HERE/PAUSE 即可恢復"; echo; fi
for r in destiny-calculator stockMCP multi-agents gitMCPApplication video-dubbing session-memory; do
  # newest real run: smoke-test.sh dry runs (they end with a .notes-preview.md, real runs never do) would hide it
  L="$(ls -t "$LOGS/$r"-*.log 2>/dev/null | while read -r f; do [ -e "${f%.log}.notes-preview.md" ] || { echo "$f"; break; }; done)"
  [ -n "$L" ] || continue
  echo "=== $r  ($(basename "$L" .log))"
  c="$HOME/.cache/auto-improve/$r.cooldown-until"
  if [ -f "$c" ] && [ "$(date +%s)" -lt "$(cat "$c")" ]; then
    echo "  ⏳ 冷卻中，$(date -d "@$(cat "$c")" '+%m-%d %H:%M') 後再跑"
  fi
  grep -E '^== ' "$L" | sed 's/^== /  /'
  if [ -s "${L%.log}.plan.json" ]; then # the planner's verdict: difficulty + goal, or why there is nothing to do
    python3 - "${L%.log}.plan.json" <<'EOF'
import json, re, sys, textwrap
try:
    out = json.load(open(sys.argv[1])).get("result") or ""
except ValueError:
    sys.exit()
skip = re.search(r"^NO_CHANGE: *(.+)", out, re.M)
level = re.search(r"^DIFFICULTY: *(\S+)", out, re.M)
plan = out.split("PLAN:", 1)[1].strip() if "PLAN:" in out else ""
text = skip.group(1) if skip else plan.split("\n\n", 1)[0]
label = "計畫：不改（NO_CHANGE）" if skip else f"計畫（{level.group(1) if level else '?'}）"
if text:
    print(f"  {label}\n" + textwrap.fill(text[:600], 110, initial_indent="    ", subsequent_indent="    "))
EOF
  fi
  for k in baseline tests; do
    f="${L%.log}.$k.txt"
    [ -f "$f" ] && echo "  $k: $(grep -E 'passed|failed|^OK|^FAILED|^Ran ' "$f" | tail -1)"
  done
done

echo "=== running now"
pgrep -af 'improve.sh|claude -p' | grep -v -e pgrep -e 'sed -E' | sed -E 's/(claude -p) .*(--model [^ ]+).*/\1 … \2/' | cut -c1-100 \
  || echo "  (nothing — idle)"

T="$(ls -t "$HOME"/.claude/projects/*cache-auto-improve-wt-*/*.jsonl 2>/dev/null | head -1)"
if [ -n "$T" ] && pgrep -f 'claude -p' >/dev/null; then
  echo "=== agent's last actions ($(basename "$(dirname "$T")" | sed 's/.*-wt-//'))"
  python3 - "$T" <<'EOF'
import json, sys
calls = []
for line in open(sys.argv[1]):
    try:
        d = json.loads(line)
    except ValueError:
        continue
    for c in (d.get("message") or {}).get("content") or []:
        if isinstance(c, dict) and c.get("type") == "tool_use":
            i = c.get("input", {})
            arg = (i.get("command") or i.get("file_path") or i.get("pattern") or i.get("query") or "").replace("\n", " ⏎ ")
            calls.append(f'{c["name"]}: {arg[:90]}')
print(f"  {len(calls)} tool calls so far")
print("\n".join("  " + x for x in calls[-5:]))
EOF
fi
