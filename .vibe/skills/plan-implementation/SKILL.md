---
name: plan-implementation
description: Turns an approved spec (plus research ADRs) into an ordered, commit-sized implementation plan — plan.md with exact files, tests, and verification per task. Use when the user says "plan this", "make an implementation plan", "how do we build this", or when a spec/research was approved. Triggers on "plan the change", "break this into tasks", "plan before we code".
user-invocable: true
---

# Plan Implementation

Stage 3 of the SDLC chain: approved `spec.md` (+ `research.md`) →
`plan.md`.

**Announce at start:** "I'm using the plan-implementation skill to write
the plan."

## Entry gate — absolute

1. Open `docs/sdlc/<folder>/spec.md`. No file or no literal
   `Status: approved` → stop, name the file that needs approval.
2. If `research.md` exists, it must also read `Status: approved`.
3. If the spec still has open technical questions and no ADRs resolve
   them → stop; research-options runs first.

## Write the plan for a stranger

The reader is a competent engineer who has never seen this repo or
conversation. They write idiomatic Python once told the exact files,
signatures, and tests. The plan is the set of decisions they cannot make
alone.

`docs/sdlc/<folder>/plan.md` contains:

1. **Header** — goal (one sentence), the spec path, global constraints
   copied verbatim from the spec (config keys, no new dependencies,
   security rules, Anki version compatibility).
2. **Ordered, commit-sized tasks** — each task is the smallest unit that
   carries its own test cycle and could be committed alone. Per task:
   - **Files**: exact paths, `Create:` / `Modify:` (with rough line hints
     for modifications)
   - **What changes**: the interface — exact names, signatures, values;
     not the body. A body appears only for an algorithm the tests do not
     determine.
   - **Verify**: the command to run or the test to write, and the output
     that means it passed. Steps follow RED-GREEN-REFACTOR: write the
     failing test → run it and watch it fail → minimal code → run and
     watch it pass → refactor → `python3 -m pytest tests -v` → commit.
   - **Branch**: `<slug>` (from the folder slug) — one feature branch
     for the whole plan; every task commits to it.
3. **What this could break** — the sync flows, dialogs, or packaging this
   touches that the tests may not cover.
4. **Verification plan** — the ladder validate-change will run:
   `python3 -m pytest tests -v`, `bash build.sh`, install the .ankiaddon
   in Anki and smoke test.

Every file the tasks touch is listed. No task depends on files that no
earlier task creates; if types flow between tasks, the plan states the
exact signatures both sides use.

## Self-interrogate before showing the human

Run this checklist yourself and fix the plan, not the human's patience:

1. **Riskiest step** — name it. Can it be made smaller or tested first?
2. **Deliberate non-choices** — list what you chose NOT to do and why.
3. **Independent verifiability** — could each task be rejected by a
   reviewer while its neighbor passes? If not, re-split.
4. **Spec coverage** — every acceptance criterion maps to at least one
   task; every requirement maps to a file. No task maps to nothing.
5. **The stranger test** — could a fresh agent implement from the plan
   alone, never seeing this conversation? Anywhere the answer is "they'd
   have to ask": add the decision.

## Present and wait

Show the human the task list (titles + files), the breakage section, and
the riskiest step. Iterate on their corrections. Then ask them to set
`Status: approved` in plan.md.

Do not write any code in this skill — not even a "quick spike". If the plan
needs information only code can give, add a research task to the plan and
get it approved.

## Handoff

Next skill: **implement-change**. It may start only after plan.md reads
`Status: approved`.
