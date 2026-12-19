"""Per-stage model settings for improve.sh (owner, 2026-12-19).

  stage_config.py show                 current settings, the allow-list and warnings, as JSON (for the n8n page)
  stage_config.py set <base64 JSON>    validate against the allow-list, then write atomically; prints "ok" or exits 2
  stage_config.py resolve <stage>      "<backend> <model> <effort> <decision>"; every token is allow-listed
  stage_config.py all                  "warning <text>" lines, then "<stage> <backend> <model> <effort> <decision>" per stage (improve.sh)

The file is auto-improve/stage-models.json (gitignored; STAGE_CONFIG overrides the path). A missing or unreadable
file, or a stage that no longer passes the allow-list, means that stage keeps today's default behaviour.
"""

import base64
import binascii
import functools
import importlib.util
import json
import os
import sys
import tempfile
from pathlib import Path

STAGES = ("plan", "exec", "tester", "docs", "translate", "review", "coord")  # exec also covers the fix round
READ_ONLY_STAGES = ("plan", "review", "coord")
# Proved 2026-12-19: real agy refused edits, gh (also via gh api, sh -c, absolute path), python writes and git commit
# under improve.sh's AGY_READONLY rules; smoke-test.sh agyreadonly covers the pipeline side.
AGY_READ_ONLY_PROVEN = True

CLAUDE_EFFORTS = ["low", "medium", "high", "auto"]
CLAUDE_MODELS = {m: CLAUDE_EFFORTS for m in ("claude-haiku-5-5", "claude-sonnet-5-5", "claude-opus-5-5")}
# agy model id = "<model>-<effort>"; auto lets Decision pick -medium or -high. Never gemini-4-carbon-*, never agy claude-*/gpt-*.
# Gemini Helium (2026-12-18) replaces Hydrogen: cheaper per task in agy; its agy ids have no "4" (gemini-helium-high).
AGY_MODELS = {m: ["low", "medium", "high", "auto"] for m in ("gemini-helium", "gemini-4-hydrogen", "gemini-4-neon")}
# AI review gates auto-merge: Opus or Neon only (owner, 2026-12-19: 「只有opus/neon」「sonnent太弱」).
REVIEW_MODELS = {"claude": {"claude-opus-5-5": ["medium", "high", "auto"]}, "agy": {"gemini-4-neon": ["high"]}}
# Opus xhigh only in the stages that run once per round (owner, 2026-12-20: 「只開放規劃或審查」); never for
# exec, tester, docs, translate or coord, and never for agy. "auto" still picks only medium or high.
XHIGH_STAGES = ("plan", "review")
XHIGH_MODEL = "claude-opus-5-5"
DECISIONS = ("decision-1", "decision-2")
FIELDS = {"backend", "model", "effort", "decision"}
MAX_PAYLOAD = 22000  # base64 characters (~16 KB of JSON)
DEFAULT = ("default", "-", "-", "-")


def _path() -> Path:
    return Path(os.environ.get("STAGE_CONFIG") or Path(__file__).with_name("stage-models.json"))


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
    if backend == "claude" and stage in XHIGH_STAGES:
        efforts = models[XHIGH_MODEL]
        models = {**models, XHIGH_MODEL: [*efforts[:-1], "xhigh", efforts[-1]]}  # before "auto"
    return models


def catalog() -> dict:
    stages = {}
    for stage in STAGES:
        agy_on = stage not in READ_ONLY_STAGES or AGY_READ_ONLY_PROVEN
        stages[stage] = {
            "claude": {"enabled": True, "why": "", "models": _models(stage, "claude")},
            "agy": {"enabled": agy_on, "why": "" if agy_on else "尚未啟用", "models": _models(stage, "agy")},
        }
    return {
        "stages": stages,
        "backends": {
            "claude": {"enabled": True, "why": ""},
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
                          "same_family_warning": same_family(config)}, ensure_ascii=False))
        return 0
    if argv[:1] == ["set"] and len(argv) == 2:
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
    print("usage: stage_config.py show | set <base64 JSON> | resolve <stage> | all", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
