## Health check (this run only: once a week per repository)

Besides the steps above, scan the repository for the structural problems the maintainer has had to raise by hand. For each one you find that has no open issue yet, open an issue whose title starts with `[協調者][健檢]`, with the measured numbers (counts, line counts, timings) and a plan split into PR-sized steps of about 300 changed lines. At most 2 issues this run; pick the ones that hurt most.

1. **Flat layout**: more than about 20 source or test files at the repository root, or tests mixed with code. Propose a folder tree by function (`tests/` mirroring the package), what imports and `mock.patch` targets would have to move with it, and phased moves with `git mv`.
2. **Files over 800 lines** (source, not tests): list them with line counts and propose a split by responsibility, one file per PR, behaviour unchanged.
3. **Tool working files under version control**: `git ls-files` shows `.impeccable/`, `docs/superpowers/`, `egm_lite_*`, editor or agent scratch folders, caches, local databases or logs. Propose untracking them and adding them to `.gitignore`; note that the local copies must stay on disk.
4. **No type checking**: no mypy (or equivalent) runs in the test command. Propose adding `mypy` as a development-only dependency, run from a test, with a baseline list of modules that pass `--strict` that may only grow. This is the one exception to the no-new-dependencies rule.
5. **Hot Python loops**: feature, indicator, backtest or scoring code that calls a Python function per row or per day (`rolling().apply`, `iterrows`, `for i in range(len(...))` over a series) on data that grows with the number of symbols, runs or days. Time the current version against a vectorised one on synthetic data and include both numbers; propose the change only when it is at least 10 times faster with identical results.
6. **Name or docs that no longer match the code**: the repository name, README or PRODUCT.md promises something the code does not do (for example a name that says MCP when there is no MCP server). Describe the mismatch; renaming is the maintainer's call, so only propose it.

Skip anything an open issue already covers, and anything listed under "Maintainer decisions" below as settled.
