"""Offline checks for stage_config.py: python3 -I test_stage_config.py (no model or network calls)."""

import base64
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE))
import stage_config as sc


def pick(backend, model="-", effort="-", decision="-"):
    return {"backend": backend, "model": model, "effort": effort, "decision": decision}


def check(stage, choice):
    return sc.validate({"stages": {stage: choice}})


# nothing set: every stage keeps today's behaviour
for stage in sc.STAGES:
    assert sc.resolve({}, stage) == ("default", "-", "-", "-"), stage

# allowed picks pass and resolve to safe tokens
config, errors = check("exec", pick("agy", "gemini-4-neon", "high"))
assert not errors, errors
assert sc.resolve(config, "exec") == ("agy", "gemini-4-neon", "high", "-")
config, errors = check("docs", pick("claude", "claude-haiku-5-5", "low"))
assert not errors and sc.resolve(config, "docs") == ("claude", "claude-haiku-5-5", "low", "-")
config, errors = check("review", pick("claude", "claude-opus-5-6", "auto"))
assert not errors and sc.resolve(config, "review") == ("claude", "claude-opus-5-6", "auto", "decision-1")
assert not check("plan", pick("agy", "gemini-4-neon", "high"))[1]  # read-only agy proven 2026-12-19

# Opus xhigh: plan and review only (owner, 2026-12-20: 「只開放規劃或審查」)
for stage in sc.XHIGH_STAGES:
    config, errors = check(stage, pick("claude", "claude-opus-5-6", "xhigh"))
    assert not errors and sc.resolve(config, stage) == ("claude", "claude-opus-5-6", "xhigh", "-"), (stage, errors)
    assert sc.catalog()["stages"][stage]["claude"]["models"]["claude-opus-5-6"][-2:] == ["xhigh", "auto"], stage
for stage in set(sc.STAGES) - set(sc.XHIGH_STAGES):
    assert check(stage, pick("claude", "claude-opus-5-6", "xhigh"))[1], stage
    assert "xhigh" not in sc.catalog()["stages"][stage]["claude"]["models"]["claude-opus-5-6"], stage
for stage, choice in (("plan", pick("claude", "claude-sonnet-5-6", "xhigh")), ("plan", pick("agy", "gemini-4-neon", "xhigh")),
                      ("review", pick("agy", "gemini-4-neon", "xhigh"))):
    assert check(stage, choice)[1], (stage, choice)
assert "xhigh" not in sc.CLAUDE_MODELS["claude-opus-5-6"], "the shared list is not changed in place"
sc.AGY_READ_ONLY_PROVEN = False  # the switch still works
assert check("review", pick("agy", "gemini-4-neon", "high"))[1]
assert sc.catalog()["stages"]["plan"]["agy"]["enabled"] is False
sc.AGY_READ_ONLY_PROVEN = True
assert not check("plan", pick("default"))[1]
assert sc.resolve(check("tester", pick("agy", "gemini-helium", "medium"))[0], "tester") == ("agy", "gemini-helium", "medium", "-")

# refused: owner rules, the review floor, not-yet-enabled options, unknown names
refused = [
    ("exec", pick("claude", "claude-fable-5-2", "high")),
    ("exec", pick("claude", "claude-opus-5-6", "xhigh")),
    ("exec", pick("agy", "gemini-4-carbon", "high")),
    ("exec", pick("agy", "claude-opus-5-6", "high")),
    ("review", pick("claude", "claude-sonnet-5-6", "high")),
    ("review", pick("claude", "claude-opus-5-6", "low")),
    ("review", pick("agy", "gemini-4-neon", "medium")),
    ("review", pick("agy", "gemini-4-hydrogen", "high")),
    ("exec", pick("gpt", "gpt-5", "high")),
    ("exec", pick("ollama")),
    ("deploy", pick("claude", "claude-opus-5-6", "high")),
    ("exec", pick("claude", "claude-opus-5-6", "auto", "decision-2")),  # not calibrated yet
    ("exec", pick("claude", "claude-opus-5-6", "high", "decision-1")),  # decision only with auto
    ("exec", pick("claude", "x; rm -rf ~", "high")),
    ("exec", {**pick("claude", "claude-opus-5-6", "high"), "extra": "1"}),
    ("exec", "claude"),
]
for stage, choice in refused:
    assert check(stage, choice)[1], (stage, choice)
assert sc.validate({"stages": {}, "other": 1})[1]
# wrong JSON types are refused, never a crash (review #6)
for bad in (["claude-opus-5-6"], {}, 5, None):
    assert check("exec", pick("claude", bad, "high"))[1], bad
    assert check("exec", pick("claude", "claude-opus-5-6", bad))[1], bad
assert check("exec", pick("claude", "claude-opus-5-6", "auto", ["decision-1"]))[1]
assert sc.validate([])[1]

# the catalog says why an option is off
cat = sc.catalog()
assert cat["backends"]["gpt"]["enabled"] is False and cat["backends"]["gpt"]["why"] == "尚未啟用"
assert cat["backends"]["ollama"]["enabled"] is False
assert cat["decisions"]["decision-2"] == {"enabled": False, "why": "尚未校準"}
assert cat["stages"]["plan"]["agy"]["enabled"] is True
assert cat["stages"]["exec"]["agy"]["enabled"] is True
assert cat["stages"]["review"]["claude"]["models"] == {"claude-opus-5-6": ["medium", "high", "xhigh", "auto"]}

with tempfile.TemporaryDirectory() as tmp:
    path = Path(tmp) / "stage-models.json"

    # missing file: all defaults, no warning
    assert sc.load(path) == ({}, [])
    # broken JSON: all defaults, one warning
    path.write_text('{"version": 1, "stages": {"exec": ')
    config, warnings = sc.load(path)
    assert config == {} and len(warnings) == 1
    # one bad stage falls back alone
    path.write_text(json.dumps({"version": 1, "stages": {
        "exec": pick("claude", "claude-fable-5-2", "high"),
        "docs": pick("claude", "claude-haiku-5-5", "low"),
    }}))
    config, warnings = sc.load(path)
    assert sc.resolve(config, "exec")[0] == "default" and sc.resolve(config, "docs")[1] == "claude-haiku-5-5"
    assert len(warnings) == 1 and "exec" in warnings[0]

    env = {**os.environ, "STAGE_CONFIG": str(path)}

    def cli(*args):
        return subprocess.run([sys.executable, "-I", str(HERE / "stage_config.py"), *args],
                              env=env, capture_output=True, text=True, check=False)

    def b64(obj):
        return base64.b64encode(json.dumps(obj).encode()).decode()

    # set writes atomically; show reports the coder/tester same-family warning but still saves
    same = {"stages": {"exec": pick("claude", "claude-sonnet-5-6", "high"),
                       "tester": pick("claude", "claude-haiku-5-5", "medium")}}
    done = cli("set", b64(same))
    assert done.returncode == 0 and done.stdout.strip() == "ok", done
    shown = json.loads(cli("show").stdout)
    assert shown["same_family_warning"] is True and shown["config"]["stages"]["tester"]["model"] == "claude-haiku-5-5"
    assert cli("resolve", "exec").stdout.split() == ["claude", "claude-sonnet-5-6", "high", "-"]

    # saving "all defaults" is a valid file, not a broken one (review #2)
    assert cli("set", b64({"version": 1, "stages": {}})).stdout.strip() == "ok"
    shown = json.loads(cli("show").stdout)
    assert shown["config"] == {} and shown["warnings"] == [], shown
    assert all(not line.startswith("warning") for line in cli("all").stdout.splitlines())
    # stage_config.py run isolated (python3 -I, as improve.sh and ssh-entry.sh do) still reads decision.py (review #1)
    code = (f"import runpy; m = runpy.run_path({str(HERE / 'stage_config.py')!r}); "
            "import sys; sys.exit(0 if m['_decision_module']() is not None else 1)")
    probe = subprocess.run([sys.executable, "-I", "-c", code],
                           capture_output=True, text=True, check=False)
    assert probe.returncode == 0, probe.stderr
    # a value with newlines in a hand-edited file stays one warning line (review #7)
    path.write_text(json.dumps({"stages": {"exec": pick("claude", "bad\n\nfoo", "high")}}))
    lines = cli("all").stdout.splitlines()
    assert len(lines) == 8 and lines[0].startswith("warning ") and all(line.strip() for line in lines), lines
    cli("set", b64(same))
    # bad input never touches the file
    before = path.read_bytes()
    for bad in ["abc;id", "!!!!", b64({"stages": {"exec": pick("claude", "claude-fable-5-2", "high")}}),
                base64.b64encode(b"not json").decode(), "A" * 30000, ""]:
        done = cli("set", bad)
        assert done.returncode == 2, (bad[:20], done)
        assert path.read_bytes() == before
    assert cli("resolve", "deploy").returncode == 2
    lines = cli("all").stdout.splitlines()
    assert lines[0] == "plan default - - -" and lines[1] == "exec claude claude-sonnet-5-6 high -" and len(lines) == 7
    path.write_text("{broken")
    lines = cli("all").stdout.splitlines()
    assert lines[0].startswith("warning ") and lines[1:] == [f"{s} default - - -" for s in sc.STAGES]

    # the SSH forced command n8n uses: only "stage-config show" and "stage-config set <base64>" get through
    def ssh(command):
        return subprocess.run([str(HERE / "ssh-entry.sh")], env={**env, "SSH_ORIGINAL_COMMAND": command},
                              capture_output=True, text=True, check=False)

    path.unlink()
    assert json.loads(ssh("cd /; stage-config show").stdout)["config"] == {}
    good = b64({"stages": {"docs": pick("claude", "claude-haiku-5-5", "low")}})
    assert ssh(f"cd /; stage-config set {good}").stdout.strip() == "ok"
    before = path.read_bytes()
    for bad in [f"stage-config set {good};id", f"stage-config set {good} x", "stage-config set a b",
                f"stage-config set {good}\nid", "stage-config set " + "A" * 22001, "stage-config set $(id)"]:
        done = ssh(bad)
        assert done.returncode != 0 and path.read_bytes() == before, (bad[:40], done.stdout)

print("stage_config: all checks passed")
