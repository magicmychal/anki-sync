---
name: refine-idea
description: Turns a rough idea, feature request, bug report, or Notion task into an approved intent.md before any design or code. Use whenever the user brings an idea, wants to add or change something, reports a bug, or mentions a Notion task — before any spec, plan, or implementation work. Triggers on "I have an idea", "I want to add/fix X", "new task from Notion", "refine this idea", "can we do something about X".
user-invocable: true
---

# Refine Idea

Stage 1 of the SDLC chain: idea → `intent.md`. This skill never writes code,
specs, or plans — only the intent.

**Announce at start:** "I'm using the refine-idea skill to capture this as
intent.md."

## Chain position

```
refine-idea (you are here) → gather-requirements → research-options
→ plan-implementation → implement-change → validate-change → notion-sync
```

Artifacts live in `docs/sdlc/YYYY-MM-DD-<slug>/` (one folder per change,
date = the day the intent was written, slug = 2-4 hyphenated words).
`Status:` in each artifact starts as `draft`; the human flips it to
`approved`. Skills must re-read the file and see `Status: approved` before
the next stage starts.

## Entry gate

Before doing anything, look at `docs/sdlc/`:

- If a folder already exists for this idea and its `intent.md` says
  `Status: approved`, do not re-refine — tell the human to continue with
  gather-requirements instead.
- If it exists with `Status: draft`, resume the refinement conversation
  rather than starting over.

## Interview: one question at a time

People haven't finished working out what they want. Your job is the
conversation an analyst would have, not a form to fill in.

1. **Look before you ask.** Read what the human pointed at (Notion task,
   error, file) and the code it connects to. Never ask a question the repo
   or their message already answers.
2. **Ask ONE question per message.** Each message: acknowledge what you
   understood, then a single open question whose answer most changes what
   gets built. Say why you're asking.
3. Keep going until all of these are concrete:
   - Problem — what hurts today, in the user's own words
   - Who uses it — which flow and which user (there may be only one)
   - What better looks like — observable outcome, not a solution
   - Constraints — Anki add-on constraints, existing auth, no cloud accounts, etc.
   - Out of scope — explicitly named, not implied
4. **Split multi-project ideas.** If the idea is really two changes that
   could ship separately, say so and ask which one starts first. One intent
   per change folder.
5. If the user says "just do it" for a truly trivial fix, respect it — but
   still write the one-paragraph intent; the chain is not optional.

If the idea came from Notion, record the task URL and page ID in the
`Source:` section before anything else, so notion-sync can find it later.

## Write intent.md

Create `docs/sdlc/YYYY-MM-DD-<slug>/intent.md` by copying
[references/intent-template.md](references/intent-template.md) and filling
every section. Open questions the interview could not settle go in
**Open questions**, not into invented answers.

Set `Status: draft`. Commit the folder (message references the folder path).

## Present and wait

Show the human the intent in digestible chunks: problem in their words,
outcome, affected parts, what is explicitly out of scope, open questions.
Invite corrections; apply them to the file. Do not move on until the human
says the intent is right — then ask them to set `Status: approved` in the
file.

## What this skill must never do

- Write or sketch code, name implementation files, or propose architecture.
- Write spec.md or plan.md — those are later stages with their own gates.
- Fill template sections with guesses instead of interview answers.

## Handoff

Next skill: **gather-requirements**. It may start only after the human has
set `Status: approved` in `docs/sdlc/<folder>/intent.md`. When it is
approved, say so and either load gather-requirements or tell the human to
ask for it.
