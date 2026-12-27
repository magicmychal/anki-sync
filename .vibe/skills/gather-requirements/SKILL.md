---
name: gather-requirements
description: Writes spec.md — Given/When/Then acceptance criteria and technical requirements mapped to real files — from an approved intent.md. Use when the user says "write the spec", "gather requirements", "turn the intent into requirements", or when an intent was approved. Triggers on "spec it", "what exactly needs to change", "requirements for this change".
user-invocable: true
---

# Gather Requirements

Stage 2 of the SDLC chain: approved `intent.md` → `spec.md`.

**Announce at start:** "I'm using the gather-requirements skill to write
the spec."

## Entry gate — absolute

1. Open `docs/sdlc/<folder>/intent.md` for this change.
2. If it does not exist, or does not literally read `Status: approved`,
   stop: tell the human which file must be approved first. Do not write any
   part of the spec from an unapproved intent.

## Read the intent, then read the code

The spec must describe this codebase, not a generic app. Before writing,
explore for real:

- Add-on entry: `__init__.py` (menu setup, action wiring)
- Sync logic: `sync.py` (HTTP client, paging, note/card writing)
- Dialogs: `dialog.py` (config dialog, progress dialog, result dialog)
- Config: `config.json` (default config schema)
- Manifest: `manifest.json` (package metadata, human_version)
- Build: `build.sh` (zip packaging into .ankiaddon)
- Tests: `tests/test_sync.py` layout, pytest conventions
- Tools: `tools/anki-addon-check/` (validation scripts)
- CI: `.github/workflows/ci.yml`

Every technical requirement names exact existing file paths. A requirement
that cannot name a real file is a guess — investigate until it can, or move
it to Open technical questions.

## Write spec.md

Create `docs/sdlc/<folder>/spec.md` from
[references/spec-template.md](references/spec-template.md). Required
content:

- **Acceptance criteria** in Given/When/Then form, each independently
  checkable; validate-change walks this list one by one later.
- **Technical requirements** mapped to exact files.
- **API changes**: new or changed server endpoints the add-on calls,
  request/response shapes.
- **Config changes**: any new `config.json` key, its default, how the
  config dialog exposes it.
- **Anki specifics**: which Anki APIs are used (collection, notes, cards,
  models, GUI), minimum Anki version impact, threading model (background
  sync with progress dialog).
- **Build/packaging impact**: `build.sh` changes, `manifest.json` version
  bump, files included/excluded from the .ankiaddon zip.
- **Security considerations**: bearer token handling (never logged, never
  in error messages), HTTPS only, response validation.
- **Edge cases** the implementation must handle.
- **Open technical questions**: anything needing a decision or research.

## Traceability check — run it explicitly

Before presenting, walk the spec against the intent:

1. Every requirement traces to a sentence in intent.md. List each mapping.
2. Anything in the intent with no requirement is a gap — add or justify it.
3. Anything unmeetable (constraint conflict, cost, architecture) is
   **flagged** with the reason, not silently dropped. Flagged concerns are
   the deliverable, not a failure.

Set `Status: draft`, commit the file.

## Present and wait

Summarize the spec in digestible chunks: acceptance criteria first (they
are what gets validated later), then flagged concerns, then open technical
questions. Wait for corrections; then ask the human to set
`Status: approved`.

## Handoff

- Open technical questions exist → next skill: **research-options**.
- None → next skill: **plan-implementation**.
- Either way, the next skill may start only after this spec.md reads
  `Status: approved` (and research.md, when it exists, likewise).
