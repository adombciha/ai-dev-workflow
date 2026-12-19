## Issue review and feature ideas (this run only: about every 20 runs per repository)

**1. Consolidate the open issues first.** List every open issue. Close `[協調者]` issues that another open issue duplicates or supersedes, with a one-line reason naming the issue that covers it. Where issues the maintainer wrote overlap, comment on them with which ones could be merged and why; never close or edit those yourself.

**2. Then brainstorm.** Step back from the roadmap and think as the product's owner would. Who uses this product, what are they trying to get done, and where does it still fail them, slow them down or leave them guessing? Read the README, PRODUCT.md and the docs, the issues left after step 1 (open and closed), the PRs closed without merge, and the maintainer decisions below. Write 3 to 5 candidate features that are not on the roadmap or in an open issue yet.

Do not open issues for the candidates: Gemini Decision picks up to 2 of them after you finish, and the pipeline opens those for the maintainer to approve or reject. Write each candidate in plain Traditional Chinese that someone who does not program can follow. The title is a short name without any `[...]` prefix. The body has these parts:
- 為什麼：who would use it and what problem it solves for them, with the evidence you found (an issue, a doc gap, a workflow that takes too many steps).
- 要做什麼：what the user sees and does, step by step.
- 不做什麼：what stays out, so the scope is clear.
- 驗收條件：checks a test can run.
- 規模：about how many PRs of about 300 changed lines.
- 風險：what could go wrong or what it costs to run.

Do not propose: anything that needs a paid service or a pay-per-use API, new dependencies, sending personal data to an outside service, anything a maintainer decision or the README rules out, or anything already proposed and rejected. If no idea clearly earns its place, propose none and say so in DIRECTION.

Put the candidates on the last line of your final reply, as one line of JSON: `IDEAS_JSON: [{"title": "...", "body": "..."}, ...]` (use `\n` for line breaks inside a body; `IDEAS_JSON: []` when there are none).
