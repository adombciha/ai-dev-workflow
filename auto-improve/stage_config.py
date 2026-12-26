"""Per-stage model settings for improve.sh (owner, 2026-12-19).

  stage_config.py show                         current settings, allow-list, warnings and a CSRF token, as JSON (for the n8n page)
  stage_config.py set <base64 JSON>            validate against the allow-list, then write atomically; prints "ok" or exits 2
  stage_config.py set-web <base64 JSON> <csrf> verify the CSRF token (exit 3 on failure), then validate and write atomically
  stage_config.py resolve <stage>              "<backend> <model> <effort> <decision>"; every token is allow-listed
  stage_config.py all                          "warning <text>" lines, then "<stage> <backend> <model> <effort> <decision>" per stage (improve.sh)

The file is auto-improve/stage-models.json (gitignored; STAGE_CONFIG overrides the path). A missing or unreadable
file, or a stage that no longer passes the allow-list, means that stage keeps today's default behaviour.
"""

import base64
import binascii
import functools
import hashlib
import hmac
import importlib.util
import json
import os
import secrets
import sys
import tempfile
import time
from pathlib import Path

STAGES = ("plan", "exec", "tester", "docs", "translate", "review", "coord")  # exec also covers the fix round
READ_ONLY_STAGES = ("plan", "review", "coord")
# Proved 2026-12-19: real agy refused edits, gh (also via gh api, sh -c, absolute path), python writes and git commit
# under improve.sh's AGY_READONLY rules; smoke-test.sh agyreadonly covers the pipeline side.
AGY_READ_ONLY_PROVEN = True
# Owner cancelled Claude subscription (2026-12-26); set CLAUDE_ENABLED=1 to re-enable Claude options.
CLAUDE_ENABLED = os.environ.get("CLAUDE_ENABLED", "0") == "1"
CLAUDE_DISABLED_WHY = "已取消訂閱"

CLAUDE_EFFORTS = ["low", "medium", "high", "auto"]
CLAUDE_MODELS = {m: CLAUDE_EFFORTS for m in ("claude-haiku-5-5", "claude-sonnet-5-6", "claude-opus-5-6")}
# agy model id = "<model>-<effort>"; auto lets Decision pick -medium or -high. Never gemini-4-carbon-*, never agy claude-*/gpt-*.
# Gemini Helium (2026-12-18) replaces Hydrogen: cheaper per task in agy; its agy ids have no "4" (gemini-helium-high).
AGY_MODELS = {m: ["low", "medium", "high", "auto"] for m in ("gemini-helium", "gemini-4-hydrogen", "gemini-4-neon")}
# AI review gates auto-merge: Opus or Neon only (owner, 2026-12-19: 「只有opus/neon」「sonnent太弱」).
REVIEW_MODELS = {"claude": {"claude-opus-5-6": ["medium", "high", "auto"]}, "agy": {"gemini-4-neon": ["high"]}}
# xhigh only for Opus and Gemini Neon in the stages that run once per round (owner, 2026-12-20 / 2026-12-26:
# 「只開放規劃或審查」); never for exec, tester, docs, translate or coord, and never for other models.
# "auto" still picks only medium or high.
XHIGH_STAGES = ("plan", "review")
XHIGH_MODELS = {"claude": "claude-opus-5-6", "agy": "gemini-4-neon"}
DECISIONS = ("decision-1", "decision-2")
FIELDS = {"backend", "model", "effort", "decision"}
MAX_PAYLOAD = 22000  # base64 characters (~16 KB of JSON)
DEFAULT = ("default", "-", "-", "-")
CSRF_TTL = 7200  # 2 hours
CSRF_FUTURE_SKEW = 60  # seconds of clock skew tolerance
CSRF_CONTEXT = "stage-models-csrf:v1:"
CSRF_EXIT = 3  # distinguishes CSRF rejection from payload validation failure (2)
_LOWER_HEX = frozenset("0123456789abcdef")


def _path() -> Path:
    return Path(os.environ.get("STAGE_CONFIG") or Path(__file__).with_name("stage-models.json"))


def _csrf_key_path() -> Path:
    if os.environ.get("STAGE_CSRF_KEY"):
        return Path(os.environ["STAGE_CSRF_KEY"])
    if os.environ.get("STAGE_CONFIG"):
        return Path(os.environ["STAGE_CONFIG"]).with_name(".stage-csrf.key")
    return Path.home() / ".cache" / "auto-improve" / "stage-models-csrf.key"


def _load_csrf_key(*, create: bool) -> bytes | None:
    key_path = _csrf_key_path()
    existed = False
    try:
        raw = key_path.read_bytes()
        if len(raw) == 32:
            return raw
        existed = True
    except FileNotFoundError:
        pass
    if not create:
        return None
    key_path.parent.mkdir(parents=True, exist_ok=True)
    key = secrets.token_bytes(32)
    fd, tmp = tempfile.mkstemp(dir=key_path.parent, prefix=".stage-csrf.")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(key)
        os.chmod(tmp, 0o600)
        if not existed:
            try:
                os.link(tmp, key_path)
            except FileExistsError:
                try:
                    existing = key_path.read_bytes()
                except OSError:
                    existing = b""
                if len(existing) == 32:
                    Path(tmp).unlink(missing_ok=True)
                    return existing
                os.replace(tmp, key_path)
                return key
            Path(tmp).unlink(missing_ok=True)
            return key
        os.replace(tmp, key_path)
        return key
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def issue_csrf(*, now: float | None = None) -> str:
    key = _load_csrf_key(create=True)
    assert key is not None
    ts = int(time.time() if now is None else now)
    nonce = secrets.token_hex(16)
    payload = f"{ts:x}.{nonce}"
    sig = hmac.new(key, (CSRF_CONTEXT + payload).encode("ascii"), hashlib.sha256).hexdigest()
    return f"{payload}.{sig}"


def verify_csrf(token: str, *, now: float | None = None) -> str:
    """Return '' if valid, otherwise a Traditional Chinese error message."""
    if not isinstance(token, str) or not (0 < len(token) <= 200):
        return "缺少驗證碼，請回設定頁重新載入後再儲存"
    parts = token.split(".")
    if len(parts) != 3:
        return "驗證碼格式不對，請回設定頁重新載入後再儲存"
    ts_hex, nonce, sig = parts
    if (
        not (1 <= len(ts_hex) <= 16)
        or len(nonce) != 32
        or len(sig) != 64
        or not all(c in _LOWER_HEX for part in parts for c in part)
    ):
        return "驗證碼格式不對，請回設定頁重新載入後再儲存"
    ts = int(ts_hex, 16)
    key = _load_csrf_key(create=False)
    if key is None:
        return "驗證碼無效或已過期，請回設定頁重新載入後再儲存"
    expected = hmac.new(key, f"{CSRF_CONTEXT}{ts_hex}.{nonce}".encode("ascii"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(sig, expected):
        return "驗證碼無效或已過期，請回設定頁重新載入後再儲存"
    current = time.time() if now is None else now
    if current - ts > CSRF_TTL or ts - current > CSRF_FUTURE_SKEW:
        return "表單已過期，請回設定頁重新載入後再儲存"
    return ""


@functools.cache
def _decision_module():
    """decision.py next to this file. Loaded by path: python3 -I keeps this directory off sys.path."""
    spec = importlib.util.spec_from_file_location("decision", Path(__file__).with_name("decision.py"))
    if spec is None or spec.loader is None:
        return None
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    except (OSError, SyntaxError):
        return None
    return module


def _decision_ready(name: str) -> bool:
    decision = _decision_module()
    calibrated = getattr(decision, "calibrated", None)
    return calibrated(name) if calibrated else name == "decision-1"


def _models(stage: str, backend: str) -> dict:
    models = REVIEW_MODELS[backend] if stage == "review" else CLAUDE_MODELS if backend == "claude" else AGY_MODELS
    xhigh_model = XHIGH_MODELS.get(backend)
    if stage in XHIGH_STAGES and xhigh_model and xhigh_model in models:
        efforts = models[xhigh_model]
        updated = [*efforts[:-1], "xhigh", efforts[-1]] if efforts[-1] == "auto" else [*efforts, "xhigh"]
        models = {**models, xhigh_model: updated}
    return models


def catalog() -> dict:
    stages = {}
    for stage in STAGES:
        agy_on = stage not in READ_ONLY_STAGES or AGY_READ_ONLY_PROVEN
        stages[stage] = {
            "claude": {"enabled": CLAUDE_ENABLED, "why": "" if CLAUDE_ENABLED else CLAUDE_DISABLED_WHY, "models": _models(stage, "claude")},
            "agy": {"enabled": agy_on, "why": "" if agy_on else "尚未啟用", "models": _models(stage, "agy")},
        }
    return {
        "stages": stages,
        "backends": {
            "claude": {"enabled": CLAUDE_ENABLED, "why": "" if CLAUDE_ENABLED else CLAUDE_DISABLED_WHY},
            "agy": {"enabled": True, "why": ""},
            "gpt": {"enabled": False, "why": "尚未啟用"},
            "ollama": {"enabled": False, "why": "尚未啟用"},  # waits for multi-agents #222
        },
        "decisions": {
            d: {"enabled": _decision_ready(d), "why": "" if _decision_ready(d) else "尚未校準"} for d in DECISIONS
        },
    }


def _check_stage(stage: str, choice) -> tuple[dict | None, str]:
    """(normalized choice or None for default, error text)."""
    if stage not in STAGES:
        return None, f"未知的階段：{str(stage)[:30]}"
    if not isinstance(choice, dict) or not set(choice) <= FIELDS:
        return None, f"{stage}：格式不對"
    if not all(isinstance(v, str) for v in choice.values()):
        return None, f"{stage}：格式不對"
    backend = choice.get("backend", "default")
    if backend == "default":
        return None, ""
    allowed = catalog()["stages"][stage].get(backend) if backend in ("claude", "agy") else None
    if not allowed or not allowed["enabled"]:
        return None, f"{stage}：{str(backend)[:20]} 不能選"
    model, effort = choice.get("model"), choice.get("effort")
    if model not in allowed["models"] or effort not in allowed["models"][model]:
        return None, f"{stage}：{str(model)[:40]}／{str(effort)[:10]} 不在允許清單"
    decision = choice.get("decision", "-")
    if effort == "auto":
        decision = "decision-1" if decision == "-" else decision
        if decision not in DECISIONS or not _decision_ready(decision):
            return None, f"{stage}：{str(decision)[:20]} 不能選"
    elif decision != "-":
        return None, f"{stage}：只有 auto 才能選 Decision"
    return {"backend": backend, "model": model, "effort": effort, "decision": decision}, ""


def validate(payload) -> tuple[dict, list[str]]:
    if not isinstance(payload, dict) or not set(payload) <= {"version", "stages"}:
        return {}, ["格式不對"]
    stages = payload.get("stages", {})
    if not isinstance(stages, dict):
        return {}, ["格式不對"]
    config, errors = {}, []
    for stage, choice in stages.items():
        normalized, error = _check_stage(stage, choice)
        if error:
            errors.append(error)
        elif normalized:
            config[stage] = normalized
    return {"version": 1, "stages": config}, errors  # all defaults is {"stages": {}}, a valid file


def load(path: Path) -> tuple[dict, list[str]]:
    """Never raises: a broken file or stage falls back to the default, with a warning."""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}, []
    except (OSError, ValueError) as exc:
        return {}, [f"{path.name} 讀不懂（{type(exc).__name__}），全部用預設"]
    if raw == {}:  # written by an earlier version for "all defaults"
        return {}, []
    stages = raw.get("stages") if isinstance(raw, dict) else None
    if not isinstance(stages, dict):
        return {}, [f"{path.name} 格式不對，全部用預設"]
    config, warnings = {}, []
    for stage, choice in stages.items():
        normalized, error = _check_stage(stage, choice)
        if error:
            warnings.append(f"{error}，這一階段用預設")
        elif normalized:
            config[stage] = normalized
    return ({"version": 1, "stages": config} if config else {}), warnings


def resolve(config: dict, stage: str) -> tuple[str, str, str, str]:
    choice = config.get("stages", {}).get(stage)
    if not choice:
        return DEFAULT
    return choice["backend"], choice["model"], choice["effort"], choice["decision"]


def same_family(config: dict) -> bool:
    coder, tester = resolve(config, "exec")[0], resolve(config, "tester")[0]
    return coder != "default" and coder == tester


def _write(path: Path, config: dict) -> None:
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".stage-models.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(config, fh, ensure_ascii=False, indent=2)
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def _set(encoded: str) -> int:
    if not encoded or len(encoded) > MAX_PAYLOAD:
        print("設定太長或是空的", file=sys.stderr)
        return 2
    try:
        payload = json.loads(base64.b64decode(encoded, validate=True).decode("utf-8"))
    except (binascii.Error, ValueError):
        print("設定不是合法的 base64 JSON", file=sys.stderr)
        return 2
    config, errors = validate(payload)
    if errors:
        print("；".join(errors), file=sys.stderr)
        return 2
    _write(_path(), config)
    print("ok")
    return 0


def main(argv: list[str]) -> int:
    if argv[:1] == ["show"] and len(argv) == 1:
        config, warnings = load(_path())
        print(json.dumps({"config": config, "catalog": catalog(), "warnings": warnings,
                          "same_family_warning": same_family(config), "csrf": issue_csrf()}, ensure_ascii=False))
        return 0
    if argv[:1] == ["set"] and len(argv) == 2:
        return _set(argv[1])
    if argv[:1] == ["set-web"] and len(argv) == 3:
        err = verify_csrf(argv[2])
        if err:
            print(err, file=sys.stderr)
            return CSRF_EXIT
        return _set(argv[1])
    if argv == ["all"]:  # improve.sh reads every stage once per run; warnings first, one per line
        config, warnings = load(_path())
        for warning in warnings:
            print("warning", " ".join(warning.split()))  # one line each: improve.sh reads line by line
        for stage in STAGES:
            print(stage, *resolve(config, stage))
        return 0
    if argv[:1] == ["resolve"] and len(argv) == 2 and argv[1] in STAGES:
        config, warnings = load(_path())
        for warning in warnings:
            print(f"stage config: {warning}", file=sys.stderr)
        print(" ".join(resolve(config, argv[1])))
        return 0
    print("usage: stage_config.py show | set <base64 JSON> | set-web <base64 JSON> <csrf> | resolve <stage> | all", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
