# AI Dev Workflow

**English** · [繁體中文](README.zh-TW.md)

Evan (Hua Chen) Lin · December 2026 · GitHub: https://github.com/adombciha

## Summary

I designed and run two systems that work together:

1. **An n8n auto-improve pipeline** (this repository). Every 10 minutes n8n starts one run on each of 5 repositories: plan → implement → independent tests → docs → checks → AI review → merge. Nobody watches the runs. The pipeline checks every result itself instead of trusting what the AI reports.
2. **[Multi-Agent Orchestrator](https://github.com/adombciha/multiple-agents-orch)** (open source, Python). A deterministic state machine coordinates PM, Architect, RD, QA and Reviewer roles and assigns each role to a local Ollama model or a cloud model. Every change happens in its own Git worktree, and delivery always needs a human confirmation.

How they fit: the pipeline improves the Orchestrator every day. The next step is to let the Orchestrator take over the pipeline's implementation stage, so simple work goes to local models and Claude is used only where it is needed, which saves tokens.

## Results (as of 2026-12-08)

| Item | Number |
|---|---|
| Pipeline running since | 2026-11-30 |
| Pull requests opened and merged by the pipeline | 94 in 8 days, across 4 repositories (Orchestrator 42, gitMCPApplication 25, stockMCP 21, destiny-calculator 6) |
| Orchestrator size | 372 commits, about 19,000 lines of Python (tests excluded), 1,700+ tests, CI on Python 3.12 and 3.13 |
| Docs | README in 5 languages, kept in sync by the pipeline in the same pull request |

## 1. The n8n auto-improve pipeline

### Flow

```
n8n schedule (every 10 minutes) → SSH → improve.sh <repo>, for 5 repositories in turn
  Pre-checks: pause switch, at most 9 runs per repository per day, skip a repository that
              still has an open pull request, skip a repository that has converged
  1.  Plan            Claude Opus reads the README, open issues, review comments on past pull
                      requests and its research notebook, then picks ONE task: an open issue →
                      a roadmap item → a bug it can reproduce. It rates the difficulty and picks the coder.
  2.  Implement       Model chosen by difficulty: Claude Sonnet / Opus, or Gemini (Antigravity CLI)
  2a. Independent tests  The model family that did not write the code writes tests from the plan;
                      only test files are kept
  2b. Docs            CHANGELOG and a Traditional Chinese user manual
  2c. Translation     When the README changed, Claude Haiku updates the other language versions
  3.  Independent check  The pipeline reruns the full test suite itself (plus ruff lint for the Orchestrator)
  4.  Mechanical gate All tests pass, under 300 changed lines of non-test code, no deleted or
                      weakened tests, CI green
  5.  AI review       Claude Opus reviews the diff looking for reasons NOT to merge; skipped when step 4 failed
  Merge: the other repositories merge automatically; the Orchestrator merges itself only for pull requests that just move code, and a human reviews every other one first
  Coordinator: Claude Opus looks at the result as a product lead and opens issues to steer the next runs
```

### Design decisions

- **Don't trust the AI's own report.** The pipeline checks test and CI results itself.
- **Code and tests come from different model families** (Claude and Gemini, either way round), so one model's blind spot does not show up in both the code and its tests. When the tests fail, the tester gets one retry, then the coder gets one, and the pull request says whether the code or the test was wrong.
- **Cheap checks first.** If the mechanical gate fails, no tokens are spent on the Opus review.
- **Closed loop.** Review findings become `[審查]` (review) issues and coordinator suggestions become `[協調者]` (coordinator) issues. The next plan takes issues first, and `Fixes #N` closes them on merge.
- **Know when to stop.** The planner accepts only work that matters to a user (an open issue, a roadmap item, a bug it can reproduce), never refactoring or polish. After 3 "nothing worth doing" answers in a row, the repository is marked converged and no longer runs, so the pipeline does not invent work.
- **Long-term memory per repository.** A research notebook records which modules each run probed and what it found. A rules file holds verified lessons that the plan, implement and review roles must all read.
- **Cost control.** Everything runs on a Claude Max subscription, no pay-per-use API. Measurements showed planning used 49% of the Claude quota, so when every open item is an issue that already states the cause and the fix, planning runs at lower effort; pull request quality decides whether that stays.
- **Per-stage models without editing the script.** The page at `http://localhost:5678/webhook/pipeline-models` (an n8n workflow, `n8n/stageModels.json`) picks the model and effort for each stage, or "auto" to let Gemini Decision pick medium or high. Changes apply from the next run. A pick that cannot start falls back to the default once, and the pull request footer says so. The page offers only allow-listed models (no Fable, no Gemini Carbon; xhigh only for Opus and Gemini Neon in the planning and AI review stages; the AI review only Opus or Gemini Neon), protects saves with a short-lived signed CSRF token (`stage_config.py`, key stored outside the repo in `~/.cache/auto-improve/`) while locking webhook CORS to localhost, and checks every save again in `stage_config.py`. Claude is disabled by default (`CLAUDE_ENABLED=0`; set `CLAUDE_ENABLED=1` to re-enable): defaults and fallbacks run on `agy` (Gemini), and runs skip cleanly when Gemini weekly quota falls below 10%.
- **Safety.** Each run works in its own Git worktree. The Gemini agent runs with deny rules against push, gh, curl/ssh, sudo and docker. The plan prompt forbids changes to CI, secrets and dependencies, and forbids tuning parameters or loosening tests to make a metric look better.
- **One way to publish.** Everything the pipeline posts to GitHub (pull requests, review comments, and the coordinator's issues and comments) goes through `auto-improve/gh-post`. On a public repository it first scans the title, body, commit messages and the lines the diff adds (what is already public on the base branch is not checked again) for personal data (home paths, emails, tokens) on this machine, then asks Gemini Decision to double-check. If either finds something, or the check reaches no verdict (the scan cannot run, Decision's answer cannot be read), nothing is pushed and the branch stays local for the maintainer; a blocked review comment is replaced by a one-line note and the full text stays in the local log. When Decision cannot be reached, the local scan alone decides; a pull request then ends with a line saying so (issues and comments get no such line). Offline checks: `python3 -I auto-improve/test_gh_post.py`.

## 2. Multi-Agent Orchestrator (open source)

https://github.com/adombciha/multiple-agents-orch

### State machine

```
PLANNING → DEVELOPING_PLAN → REVIEWING_PLAN → IMPLEMENTING
→ TESTING → REVIEWING_CODE → WAITING_FOR_DELIVERY → COMPLETED
```

A QA failure or a Reviewer rejection returns to IMPLEMENTING. Past the retry limit the run stops in WAITING_FOR_OWNER, and a human decides: pass, revise or reject.

### Design decisions

- **Roles.** PM analyzes the request and adds specialists when needed (UI/UX, DevOps, FAE and others), Architect reviews the plan, RD implements, QA runs the tests and backs its verdict with evidence, Reviewer checks the request, plan, test results and diff, Assistant writes the CHANGELOG.
- **Multi-backend routing.** Local Ollama, Antigravity CLI (Gemini / Claude) and Codex. A small local model only decides the route, and it sees a task summary, never the full prompt. If routing fails, a fixed order is used.
- **Models managed like a small company.** Local models are "staff" with a trust weight that follows their results; cloud models are "vendors" with a separate scorecard. QA votes are weighted. When local staff keep failing a task, it goes to the best-rated vendor.
- **Company memory.** SQLite + FTS5 stores lessons from failures and feeds them into later prompts (RAG). Only fixed code paths write to it, never model output directly, so prompt injection cannot poison long-term memory. Cloud models never see it.
- **Reliable operation.** Atomic state snapshots, a run lock, pauses at step boundaries, review feedback kept across restarts. Delivery shows a Git preview first and needs a second confirmation with a token; a normal continue never merges.
- **Observability.** Token usage logged through LiteLLM (no prompts or outputs stored), and a local GUI that shows the state and the actions available.

## 3. Environment

- WSL2 + Docker: n8n, Qdrant (vector database). Unattended runs stay out of ai-memory: it captures only repositories that carry a `.ai-memory.toml` marker, pipeline worktrees carry none, and pipeline agents are denied its MCP tools.
- Ollama on the Windows host for local models; `ollama-proxy/` lets containers reach it.
- A status page served by an n8n webhook: progress per repository, runs today, convergence state.

## Repositories the pipeline maintains

| Repository | What it is | Visibility |
|---|---|---|
| [multiple-agents-orch](https://github.com/adombciha/multiple-agents-orch) | The Multi-Agent Orchestrator above | public |
| [video-dubbing](https://github.com/adombciha/video-dubbing) | Local video dubbing, Chinese ↔ English; speech recognition, translation and speech synthesis all run on the local machine | public |
| [destiny-calculator](https://github.com/adombciha/destiny-calculator) | Streamlit astrology chart tool (Zi Wei Dou Shu, BaZi, Western and Vedic astrology and more) | public |
| stockMCP | Taiwan market index analyzer with an MCP server | private |
| gitMCPApplication | Desktop app: pick files, let an AI draft a Conventional Commits message, review it, commit and push | private |

## What is in this repository

| Path | Purpose |
|---|---|
| `auto-improve/improve.sh` | The pipeline: one run produces at most one pull request |
| `auto-improve/*-prompt.md` | Prompts for each role: plan, execute, test, fix, docs, translate, review, coordinator |
| `auto-improve/smoke-test.sh` | End-to-end checks of `improve.sh` with a fake `claude` CLI: no model calls, no push |
| `auto-improve/status.sh` | Status report for the n8n status page |
| `auto-improve/ssh-entry.sh` | SSH forced command: n8n's key can only run `improve <repo>` or `status` |
| `auto-improve/notes/multi-agents.rules.md` | Example of a per-repository rules file |
| `n8n/autoImproveNight1.json` | The n8n workflow: schedule → 5 SSH nodes (credentials not included) |
| `docker-compose.yml` | n8n and Qdrant, bound to localhost only |
| `ollama-proxy/ollama_proxy.py` | Forwards container traffic to Ollama on the Windows host |

This is a snapshot of a personal setup: it expects the target repositories under `$HOME`, a logged-in `claude` CLI, the Antigravity CLI (`agy`) and `gh`. Run logs and the per-repository research notebooks are not included.
