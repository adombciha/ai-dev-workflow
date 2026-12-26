#!/usr/bin/env bash
# Forced command for n8n's SSH key (see authorized_keys): the key can run improve.sh, redesign.sh, stage_config.py or
# the read-only status.sh and nothing else. n8n sends e.g. "cd /; improve stockMCP"; only the
# trailing "improve <repo>" or "status" is honoured — the rest of the string is never executed.
set -euo pipefail
case "${SSH_ORIGINAL_COMMAND:-}" in
  status | *" status" | *";status") exec "$(dirname "$0")/status.sh" ;;
esac
# Per-stage model settings page (owner, 2026-12-19): "stage-config show" or "stage-config set <base64 JSON> <csrf>".
# stage_config.py verifies the CSRF token and checks the settings against its allow-list; the payload may hold base64
# characters only (its length cap is in stage_config.py: a bounded {1,N} here makes bash's regex crawl).
case "${SSH_ORIGINAL_COMMAND:-}" in
  *"stage-config show") exec python3 -I "$(dirname "$0")/stage_config.py" show ;;
esac
if [[ "${SSH_ORIGINAL_COMMAND:-}" =~ (^|[[:space:]\;])stage-config\ set\ ([A-Za-z0-9+/=]+)\ ([0-9a-f]+\.[0-9a-f]+\.[0-9a-f]+)$ ]]; then
  exec python3 -I "$(dirname "$0")/stage_config.py" set-web "${BASH_REMATCH[2]}" "${BASH_REMATCH[3]}"
fi
# Manual-only UI redesign (owner, 2026-12-16): "redesign <repo> <agy|claude>"; never merges, see redesign.sh.
for repo in destiny-calculator stockMCP; do
  for engine in agy claude; do
    case "${SSH_ORIGINAL_COMMAND:-}" in
      *"redesign $repo $engine") exec "$(dirname "$0")/redesign.sh" "$repo" "$engine" ;;
    esac
  done
done
for repo in destiny-calculator stockMCP multi-agents gitMCPApplication video-dubbing; do
  case "${SSH_ORIGINAL_COMMAND:-}" in
    *"improve $repo") exec "$(dirname "$0")/improve.sh" "$repo" ;;
  esac
done
echo '{"status":"error","detail":"command not allowed; send: improve <destiny-calculator|stockMCP|multi-agents|gitMCPApplication|video-dubbing>, redesign <destiny-calculator|stockMCP> <agy|claude>, stage-config show|set <base64> <csrf>, or status"}'
exit 1
