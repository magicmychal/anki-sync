---
name: implement-change
description: Implements an approved plan.md task by task — one branch per feature, strict RED-GREEN-REFACTOR, commits referencing the change folder. Use when the user says "go", "implement it", "start coding", "do task N", or when a plan was approved. Triggers on "implement the plan", "let's build it", "next task".
user-invocable: true
---

# Implement Change

Stage 4 of the SDLC chain: approved `plan.md` → code + tests.

**Announce at start:** "I'm using the implement-change skill to execute the
plan."

## Entry gate — absolute

1. Open `docs/sdlc/<folder>/plan.md`. No file or no literal
   `Status: approved` → **no code gets written.** Say what must be
   approved. The chain from intent → spec → plan is not a formality; it is
   the only record of what was asked and decided.
2. Confirm the spec (and research.md, if present) are also `approved`.

## Per-task loop

For each task in plan order — never ahead of it:

1. **Branch**: one feature branch `<slug>` per change (from the folder
   slug; `git checkout -b <slug>` once per feature — every task of the
   plan lands on it; worktree only if the human asked for one).
2. **RED**: write the failing test the plan names. Run it
   (`python3 -m pytest tests -v`). **Watch it fail.** If it passes without
   the change, it tests nothing — fix the test.
3. **GREEN**: write the minimal code that makes it pass. Run the test.
   Watch it pass.
4. **REFACTOR**: clean up while staying green; re-run the test.
5. **Check**: `python3 -m pytest tests -v` clean before committing.
6. **Commit**: message references the change folder and task, e.g.
   `Add <thing> (<slug>, task N) — docs/sdlc/<folder>/plan.md task N` —
   all tasks commit to the same `<slug>` branch.
   The failing test and the code that makes it pass go in the same commit.
7. Move to the next task.

Never skip a step because the change "is too small for a test". No
failing-test-first means delete the code and start over.

## Reality diverges from the plan

It will. The rule is not "never deviate" — it is "never deviate silently":

- **Wrong file list / better structure**: update `plan.md` first, then make
  the change, then commit plan.md **in the same commit** as the divergence
  it authorizes. Never touch an unlisted file without this.
- **A test cannot be written as planned** (API differs, mock impossible):
  update plan.md in the same commit, with the reason.
- **A task reveals a hole in the spec**: stop and surface it to the human.
  Do not decide product behavior alone.
- **Blocked** (dependency missing, Anki API limitation): stop and ask.
  Rulings are recorded, not improvised.

## Never

- Skip or weaken a failing test (no `.skip`, no reduced assertion, no
  changed threshold) — a failing test is information, not an obstacle.
- Work ahead of the plan, batch tasks, or leave a task half-done.
- Leave `plan.md` stale: the plan is what validate-change checks the diff
  against.

## Done-vs-plan summary

After the final task, write the summary into `docs/sdlc/<folder>/plan.md`
under `## Done vs plan`: per task — as planned / diverged (with the commit
that recorded it) / skipped (why). Then present it to the human.

## Handoff

Next skill: **validate-change**. The human triggers it (or you propose it
once the summary is in). Implementation being "done" means nothing until
validation passes.
