---
name: validate-change
description: Runs the full verification ladder — tests, build, .ankiaddon packaging, Anki smoke test, spec acceptance criteria — and writes validation.md. Use when implementation reports done or the user says "validate", "ship it", "is this done", "does it work in Anki". Triggers on "validate the change", "smoke test the add-on", "ready to ship?".
user-invocable: true
---

# Validate Change

Stage 5 of the SDLC chain: implementation done → `validation.md`. Nothing
is "done" until this passes.

**Announce at start:** "I'm using the validate-change skill to verify the
change."

**Core principle: evidence before claims, always.** Every step below is
actually run, its output captured into validation.md. "Should pass" is a
lie you tell yourself; the output is the truth.

## Entry gate

1. `docs/sdlc/<folder>/plan.md` reads `Status: approved` and contains a
   `## Done vs plan` summary (implement-change finished). Otherwise stop:
   implementation is not done.
2. No plan.md approved → there is nothing valid to validate. Say so.

## Verification ladder

Run in order; a step failing blocks the next. Capture the command, exit
status, and the relevant output lines for each.

1. **Tests**: `python3 -m pip install -r requirements-dev.txt` then
   `python3 -m pytest tests -v`.
2. **Build**: `bash build.sh` — produces `dist/language-skill-up-sync.ankiaddon`.
   Verify the zip contents with `unzip -l`.
3. **Anki smoke test**:
   - Install the .ankiaddon in Anki (Tools → Add-ons → Install from file).
   - Restart Anki (add-ons load once at startup).
   - Verify the menu item appears under Tools.
   - Open the config dialog, set a token and server URL, save.
   - Run a sync (Tools → Sync with Language Skill Up) against a test
     server or the production server with a valid token.
   - Verify the result dialog shows correct added/updated/skipped counts.
   - Check the created notes/cards in the expected deck.
4. **Spec acceptance criteria**: walk every Given/When/Then in spec.md one
   by one. For each: Pass or Fail, with the evidence (command output,
   dialog description, deck inspection) that proves it. No criterion is
   marked Pass from memory.
5. **Security checklist**: work through
   [references/security-checklist.md](references/security-checklist.md) —
   no secrets in the diff, token never logged, HTTPS enforced, no new
   external dependencies without approval. Show the `git diff` against
   the base branch when checking for secrets.

## Write validation.md

`docs/sdlc/<folder>/validation.md`: the ladder with captured evidence, the
acceptance-criteria table, the security checklist, and a verdict.

## Failure blocks done

Any Fail or error: the change is not done. Propose fixes (concrete, tied
to the failing evidence), let the human pick, loop back through
implement-change (updating plan.md if the fix diverges), and re-run the
ladder from the failing step. Never mark a failed criterion Pass to
"unblock" — that is the exact failure this skill exists to prevent.

## All-pass

Write the verdict, commit validation.md, and ask the human for the ship
decision: **merge / keep on branch / discard**. Then remind them to update
the Notion task via the **notion-sync** skill.

## Handoff

Next skill: **notion-sync** — mirror the gate status and attach the
validation summary to the Notion task.
