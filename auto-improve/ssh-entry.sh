#!/usr/bin/env bash
# Forced command for n8n's SSH key (see authorized_keys): the key can run improve.sh, redesign.sh or the
# read-only status.sh and nothing else. n8n sends e.g. "cd /; improve stockMCP"; only the
# trailing "improve <repo>" or "status" is honoured — the rest of the string is never executed.
set -euo pipefail
case "${SSH_ORIGINAL_COMMAND:-}" in
  status | *" status" | *";status") exec "$(dirname "$0")/status.sh" ;;
esac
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
echo '{"status":"error","detail":"command not allowed; send: improve <destiny-calculator|stockMCP|multi-agents|gitMCPApplication|video-dubbing>, redesign <destiny-calculator|stockMCP> <agy|claude>, or status"}'
exit 1
