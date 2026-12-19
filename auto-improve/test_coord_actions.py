"""Offline checks for coord_actions.py: python3 -I test_coord_actions.py (fake gh-post and gh, no network)."""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).parent

with tempfile.TemporaryDirectory() as tmp:
    tmp = Path(tmp)
    posted = tmp / "posted.jsonl"
    (tmp / "gh-post").write_text(
        "#!/usr/bin/env python3\nimport json, sys\n"
        f"open({str(posted)!r}, 'a').write(json.dumps(sys.argv[1:]) + '\\n')\n"
    )
    (tmp / "gh").write_text(  # gh issue view N --json title -q .title
        "#!/bin/sh\ncase \"$3\" in 7) echo '[協調者] old idea' ;; *) echo 'maintainer issue' ;; esac\n"
    )
    for name in ("gh-post", "gh"):
        (tmp / name).chmod(0o755)

    def run(reply: str, can_open: str = "yes", dry: str = "0") -> list:
        posted.unlink(missing_ok=True)
        out = tmp / "coord.json"
        out.write_text(json.dumps({"response": reply}))
        env = {**os.environ, "GH_POST": str(tmp / "gh-post"), "COORD_CAN_OPEN": can_open, "DRY_RUN": dry,
               "PATH": f"{tmp}:{os.environ['PATH']}"}
        done = subprocess.run([sys.executable, "-I", str(HERE / "coord_actions.py"), str(out)],
                              env=env, capture_output=True, text=True, check=False)
        assert done.returncode == 0, done.stderr
        return [json.loads(line) for line in posted.read_text().splitlines()] if posted.exists() else []

    def reply(actions) -> str:
        return "DIRECTION: 方向正確\nACTIONS:\n- see below\nACTIONS_JSON: " + json.dumps(actions, ensure_ascii=False)

    create = {"op": "issue_create", "title": "[協調者] 下一步", "body": "背景"}
    assert run(reply([create])) == [["issue", "create", "--title", "[協調者] 下一步", "--body", "背景"]]
    # at most 2 new issues, only [協調者] titles, only when allowed
    assert len(run(reply([create, create, create]))) == 2
    assert run(reply([{**create, "title": "no prefix"}])) == []
    assert run(reply([create]), can_open="no") == []
    # comments; closing only the coordinator's own issues
    comment = {"op": "issue_comment", "number": 12, "body": "建議"}
    assert run(reply([comment])) == [["issue", "comment", "12", "--body", "建議"]]
    assert run(reply([{"op": "pr_comment", "number": 5, "body": "x"}])) == [["pr", "comment", "5", "--body", "x"]]
    assert run(reply([{"op": "issue_close", "number": 7, "comment": "已完成"}])) == [
        ["issue", "close", "7", "--comment", "已完成"]
    ]
    assert run(reply([{"op": "issue_close", "number": 8, "comment": "x"}])) == []  # the maintainer's issue
    # dry run, unknown ops, bad numbers, broken or missing JSON: nothing posted, no crash
    assert run(reply([create, comment]), dry="1") == []
    assert run(reply([{"op": "repo_delete"}, {"op": "issue_comment", "number": "1; id", "body": "x"}])) == []
    assert run("DIRECTION: x\nACTIONS_JSON: [not json") == []
    assert run("DIRECTION: x\nACTIONS:\n- none") == []

print("coord_actions: all checks passed")
