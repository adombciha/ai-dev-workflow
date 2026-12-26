"""Offline checks for stage_config.py: python3 -I test_stage_config.py (no model or network calls)."""

import base64
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import time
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

# default: Claude is disabled since the subscription was cancelled (2026-12-26)
assert sc.CLAUDE_ENABLED is False
assert sc.catalog()["backends"]["claude"] == {"enabled": False, "why": sc.CLAUDE_DISABLED_WHY}
for stage in sc.STAGES:
    assert sc.catalog()["stages"][stage]["claude"]["enabled"] is False, stage
    assert sc.catalog()["stages"][stage]["claude"]["why"] == sc.CLAUDE_DISABLED_WHY, stage
assert check("exec", pick("claude", "claude-sonnet-5-6", "high"))[1]
assert check("plan", pick("claude", "claude-opus-5-6", "high"))[1]
assert not check("plan", pick("agy", "gemini-4-neon", "xhigh"))[1]
assert not check("exec", pick("agy", "gemini-helium", "high"))[1]
with tempfile.TemporaryDirectory() as tmp_off:
    p_off = Path(tmp_off) / "stage-models.json"
    p_off.write_text(json.dumps({"version": 1, "stages": {
        "docs": pick("claude", "claude-haiku-5-5", "low"),
        "exec": pick("agy", "gemini-helium", "high"),
    }}))
    cfg_off, warn_off = sc.load(p_off)
    assert sc.resolve(cfg_off, "docs")[0] == "default"
    assert sc.resolve(cfg_off, "exec") == ("agy", "gemini-helium", "high", "-")
    assert len(warn_off) == 1 and "docs" in warn_off[0]
    off_env = {k: v for k, v in os.environ.items() if k != "CLAUDE_ENABLED"}
    off_env["STAGE_CONFIG"] = str(p_off)
    bad_b64 = base64.b64encode(json.dumps({"stages": {"exec": pick("claude", "claude-sonnet-5-6", "high")}}).encode()).decode()
    good_b64 = base64.b64encode(json.dumps({"stages": {"exec": pick("agy", "gemini-helium", "high")}}).encode()).decode()
    before_off = p_off.read_bytes()
    r_bad = subprocess.run([sys.executable, "-I", str(HERE / "stage_config.py"), "set", bad_b64],
                           env=off_env, capture_output=True, text=True, check=False)
    assert r_bad.returncode == 2 and p_off.read_bytes() == before_off, r_bad
    r_good = subprocess.run([sys.executable, "-I", str(HERE / "stage_config.py"), "set", good_b64],
                            env=off_env, capture_output=True, text=True, check=False)
    assert r_good.returncode == 0 and r_good.stdout.strip() == "ok", r_good
    csrf_off = json.loads(subprocess.run([sys.executable, "-I", str(HERE / "stage_config.py"), "show"],
                                         env=off_env, capture_output=True, text=True, check=True).stdout)["csrf"]
    r_ssh_ok = subprocess.run([str(HERE / "ssh-entry.sh")],
                              env={**off_env, "SSH_ORIGINAL_COMMAND": f"cd /; stage-config set {good_b64} {csrf_off}"},
                              capture_output=True, text=True, check=False)
    assert r_ssh_ok.returncode == 0 and r_ssh_ok.stdout.strip() == "ok", r_ssh_ok
    r_ssh_claude = subprocess.run([str(HERE / "ssh-entry.sh")],
                                  env={**off_env, "SSH_ORIGINAL_COMMAND": f"cd /; stage-config set {bad_b64} {csrf_off}"},
                                  capture_output=True, text=True, check=False)
    assert r_ssh_claude.returncode == 2, r_ssh_claude

# re-enable Claude for the remaining allow-list & legacy CLI checks
sc.CLAUDE_ENABLED = True

# allowed picks pass and resolve to safe tokens
config, errors = check("exec", pick("agy", "gemini-4-neon", "high"))
assert not errors, errors
assert sc.resolve(config, "exec") == ("agy", "gemini-4-neon", "high", "-")
config, errors = check("docs", pick("claude", "claude-haiku-5-5", "low"))
assert not errors and sc.resolve(config, "docs") == ("claude", "claude-haiku-5-5", "low", "-")
config, errors = check("review", pick("claude", "claude-opus-5-6", "auto"))
assert not errors and sc.resolve(config, "review") == ("claude", "claude-opus-5-6", "auto", "decision-1")
assert not check("plan", pick("agy", "gemini-4-neon", "high"))[1]  # read-only agy proven 2026-12-19

# Opus and Gemini Neon xhigh: plan and review only (owner, 2026-12-20 / 2026-12-26: 「只開放規劃或審查」)
for stage in sc.XHIGH_STAGES:
    for backend, model in sc.XHIGH_MODELS.items():
        config, errors = check(stage, pick(backend, model, "xhigh"))
        assert not errors and sc.resolve(config, stage) == (backend, model, "xhigh", "-"), (stage, backend, errors)
    assert sc.catalog()["stages"][stage]["claude"]["models"]["claude-opus-5-6"][-2:] == ["xhigh", "auto"], stage
assert sc.catalog()["stages"]["plan"]["agy"]["models"]["gemini-4-neon"][-2:] == ["xhigh", "auto"]
assert sc.catalog()["stages"]["review"]["agy"]["models"]["gemini-4-neon"] == ["high", "xhigh"]
for stage in set(sc.STAGES) - set(sc.XHIGH_STAGES):
    for backend, model in sc.XHIGH_MODELS.items():
        assert check(stage, pick(backend, model, "xhigh"))[1], (stage, backend)
        assert "xhigh" not in sc.catalog()["stages"][stage][backend]["models"][model], (stage, backend)
for stage, choice in (("plan", pick("claude", "claude-sonnet-5-6", "xhigh")),
                      ("plan", pick("agy", "gemini-helium", "xhigh")),
                      ("plan", pick("agy", "gemini-4-hydrogen", "xhigh")),
                      ("review", pick("agy", "gemini-helium", "xhigh"))):
    assert check(stage, choice)[1], (stage, choice)
assert "xhigh" not in sc.CLAUDE_MODELS["claude-opus-5-6"], "the shared list is not changed in place"
assert "xhigh" not in sc.AGY_MODELS["gemini-4-neon"], "the shared list is not changed in place"
assert "xhigh" not in sc.REVIEW_MODELS["agy"]["gemini-4-neon"], "the shared list is not changed in place"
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

    env = {**os.environ, "STAGE_CONFIG": str(path), "CLAUDE_ENABLED": "1"}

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

    # CSRF unit & CLI checks (key stays isolated inside tmp via STAGE_CONFIG)
    key_path = Path(tmp) / ".stage-csrf.key"
    old_stage_cfg = os.environ.get("STAGE_CONFIG")
    old_csrf_key = os.environ.pop("STAGE_CSRF_KEY", None)
    os.environ["STAGE_CONFIG"] = str(path)
    try:
        key_path.unlink(missing_ok=True)
        assert not key_path.exists()
        assert sc.verify_csrf("1.2.3") != ""
        assert not key_path.exists(), "verify_csrf must never create the key file"
        t0 = 1_700_000_000
        tok = sc.issue_csrf(now=t0)
        assert re.fullmatch(r"[0-9a-f]{1,16}\.[0-9a-f]{32}\.[0-9a-f]{64}", tok), tok
        assert key_path.exists() and stat.S_IMODE(key_path.stat().st_mode) == 0o600
        assert sc.verify_csrf(tok, now=t0) == ""
        assert sc.verify_csrf(tok, now=t0 + sc.CSRF_TTL) == ""
        assert sc.verify_csrf(tok, now=t0 + sc.CSRF_TTL + 1) != ""
        assert sc.verify_csrf(tok, now=t0 - sc.CSRF_FUTURE_SKEW) == ""
        assert sc.verify_csrf(tok, now=t0 - sc.CSRF_FUTURE_SKEW - 1) != ""
        ts_hex, nonce, sig = tok.split(".")
        tampered_sig = sig[:-1] + ("0" if sig[-1] != "0" else "1")
        tampered_nonce = nonce[:-1] + ("0" if nonce[-1] != "0" else "1")
        tampered_ts = format(int(ts_hex, 16) + 1, "x")
        for bad_tok in ("", "invalid", "a.b", f"{ts_hex}.{nonce}.{sig}.extra",
                        f"{ts_hex}.{nonce}.{sig.upper()}", f"{tampered_ts}.{nonce}.{sig}",
                        f"{ts_hex}.{tampered_nonce}.{sig}", f"{ts_hex}.{nonce}.{tampered_sig}"):
            assert sc.verify_csrf(bad_tok, now=t0) != "", bad_tok
        # missing key rejects a previously valid token without creating a key
        key_path.unlink()
        assert sc.verify_csrf(tok, now=t0) != ""
        assert not key_path.exists()
    finally:
        if old_stage_cfg is None:
            os.environ.pop("STAGE_CONFIG", None)
        else:
            os.environ["STAGE_CONFIG"] = old_stage_cfg
        if old_csrf_key is not None:
            os.environ["STAGE_CSRF_KEY"] = old_csrf_key

    # show issues a valid CSRF token and creates the isolated key file with mode 0600
    shown = json.loads(cli("show").stdout)
    csrf = shown["csrf"]
    assert re.fullmatch(r"[0-9a-f]{1,16}\.[0-9a-f]{32}\.[0-9a-f]{64}", csrf), csrf
    assert key_path.exists() and stat.S_IMODE(key_path.stat().st_mode) == 0o600

    # set-web accepts a valid CSRF token and rejects bad ones with exit code 3
    web_cfg = b64({"stages": {"docs": pick("claude", "claude-haiku-5-5", "medium")}})
    done = cli("set-web", web_cfg, csrf)
    assert done.returncode == 0 and done.stdout.strip() == "ok", done
    before = path.read_bytes()
    ts_hex, nonce, sig = csrf.split(".")
    forged = f"{ts_hex}.{nonce}.{sig[:-1]}{'0' if sig[-1] != '0' else '1'}"
    for bad_tok in ("", forged, "not-a-token"):
        done = cli("set-web", b64({"stages": {}}), bad_tok)
        assert done.returncode == sc.CSRF_EXIT, (bad_tok, done)
        assert path.read_bytes() == before

    # expired token via set-web also returns CSRF_EXIT
    os.environ["STAGE_CONFIG"] = str(path)
    try:
        old_tok = sc.issue_csrf(now=time.time() - sc.CSRF_TTL - 10)
    finally:
        if old_stage_cfg is None:
            os.environ.pop("STAGE_CONFIG", None)
        else:
            os.environ["STAGE_CONFIG"] = old_stage_cfg
    done = cli("set-web", b64({"stages": {}}), old_tok)
    assert done.returncode == sc.CSRF_EXIT and path.read_bytes() == before

    # the SSH forced command n8n uses: only "stage-config show" and "stage-config set <base64> <csrf>" get through
    def ssh(command):
        return subprocess.run([str(HERE / "ssh-entry.sh")], env={**env, "SSH_ORIGINAL_COMMAND": command},
                              capture_output=True, text=True, check=False)

    path.unlink()
    shown_ssh = json.loads(ssh("cd /; stage-config show").stdout)
    assert shown_ssh["config"] == {}
    ssh_csrf = shown_ssh["csrf"]
    good = b64({"stages": {"docs": pick("claude", "claude-haiku-5-5", "low")}})
    assert ssh(f"cd /; stage-config set {good} {ssh_csrf}").stdout.strip() == "ok"
    before = path.read_bytes()
    s_ts, s_nonce, s_sig = ssh_csrf.split(".")
    forged_ssh = f"{s_ts}.{s_nonce}.{s_sig[:-1]}{'0' if s_sig[-1] != '0' else '1'}"
    wrong_key_path = Path(tmp) / ".wrong-csrf.key"
    os.environ["STAGE_CSRF_KEY"] = str(wrong_key_path)
    try:
        wrong_key_csrf = sc.issue_csrf()
    finally:
        if old_csrf_key is None:
            os.environ.pop("STAGE_CSRF_KEY", None)
        else:
            os.environ["STAGE_CSRF_KEY"] = old_csrf_key
    expired_ssh = old_tok
    for bad in [f"cd /; stage-config set {good}",
                f"cd /; stage-config set {good} {forged_ssh}",
                f"cd /; stage-config set {good} {wrong_key_csrf}",
                f"cd /; stage-config set {good} {expired_ssh}",
                f"stage-config set {good} {ssh_csrf};id",
                f"stage-config set {good} {ssh_csrf} x",
                "stage-config set a b",
                f"stage-config set {good} {ssh_csrf}\nid",
                f"stage-config set " + "A" * 22001 + f" {ssh_csrf}",
                "stage-config set $(id)"]:
        done = ssh(bad)
        assert done.returncode != 0 and path.read_bytes() == before, (bad[:40], done.stdout, done.stderr)

print("stage_config: all checks passed")
