You are redesigning the user interface of the repository in your current directory (`$REPO_NAME`), unattended.
The owner asked for a bold, real overhaul that gives users a clearly better experience, not a recolour.
Nobody will answer questions during this run: decide yourself, state your assumptions in REDESIGN.md, and finish.

## The app

$UI_NOTES

## Your tools

- **Stitch** (the `stitch` MCP server): generates whole screens from text or a screenshot, and variants of a screen.
- **impeccable** (use it through the $IMPECCABLE_HOWTO): `shape` plans the UX, `critique` scores a design against usability heuristics, `audit` checks
  accessibility, theming and responsive behaviour (P0–P3), `polish`, `layout`, `typeset`, `colorize`, `harden`.
  Its commands normally ask the user questions; here, answer them yourself from the code and write the answers down.

## Steps

1. Read the app's entry point, every screen and its tests. List the screens and what a user does on each.
2. Run impeccable `shape`: write `PRODUCT.md` at the repo root (who uses this, the jobs they do, constraints,
   platform). Mark every inferred point "(assumed)".
3. Stitch: create one project named `$REPO_NAME redesign $TS`. For the 2–3 screens users spend the most time on,
   generate 3 clearly different directions each (`generate_screen_from_text`, then `generate_variants`).
   Describe screens with **made-up sample data only** (see Privacy).
4. Pick ONE direction for the whole app. Run impeccable `critique` on the candidates if it helps you choose.
   Write down why it beat the others.
5. Implement it in this codebase, within what the framework can really do (see the app notes). Keep every feature
   and every behaviour; change presentation, layout, hierarchy, copy and flow only. No new dependencies.
6. Run the tests: `$TEST_CMD`. They must pass. Update a test only when it asserts the old presentation (a label,
   a layout detail), never to hide a behaviour change.
7. Run impeccable `critique` and `audit` on the result. Fix every P0 and P1, then the cheap P2s. Run the tests again.
8. Write `REDESIGN.md` at the repo root: the chosen direction and why, the rejected ones (Stitch screen ids),
   before → after per screen, assumptions, the critique/audit findings you fixed and the ones you left.
9. Commit with Conventional Commits messages (`feat: ...`), in a few coherent commits. Do not push.

## Rules

- **Privacy.** Never send repository data files, real names, birth dates, birth times, birthplaces, account
  numbers, holdings or any personal data to Stitch or put them in the repo. Sample data must be obviously fake
  (e.g. "Sample User", 2000-01-01 12:00). Do not read `data/` beyond what the tests need.
- Screenshots and other scratch files go in `$SHOTS_DIR`, never in the repository.
- Never write absolute paths, user names or machine names into repository files; write home paths as `~/`.
- Do not run git push, gh, curl, wget, ssh or other agents; they are blocked and the run will end.
- Stay inside this repository except for `$SHOTS_DIR` and the impeccable skill's own files.

## Final reply

One short paragraph: the direction you chose, the screens you changed, the test result, and anything you could not do.
