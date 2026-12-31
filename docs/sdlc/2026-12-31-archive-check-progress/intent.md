# Intent: Show progress during the Anki archive check

Author: Michal Pawlicki · Date: 2026-12-31 · Status: draft

## Problem

While testing the add-on, Michal saw the migration feedback and the synced
cards, followed by an unexplained quiet interval before the audio phase and
summary. The archive check runs between those phases, but the user is not
told that Anki is checking archived or restored notes. The user cannot tell
whether the sync is still working or has stalled.

## Proposed outcome

After this change, a user running a sync sees count-based archive-check
progress (`done`/`total`) while archive data is being retrieved and applied.
The indicator appears only when the server returns archive data; a 404
fallback does not show it. The user can tell that Anki is still processing
archive and restore signals instead of leaving an unexplained pause between
the cards and audio phases.

## Affected parts of the app

- The Anki add-on's sync progress UI.
- The existing archive-check phase between note synchronization and audio
  synchronization.
- Unit tests and the local real-Anki regression check for the progress
  behavior.
- The repository agent instructions, which record the counter-based sync
  progress convention.

## Constraints

- Anki 2.1.50+ compatibility and public Anki APIs only.
- Python standard library and PyQt only; no new dependencies.
- Existing HTTPS and bearer-token handling must remain unchanged, and the
  token must never be logged or exposed.
- Archive, restore, suspension, and deletion behavior must not change.
- Existing notes, cards, media, and old-server fallback behavior must be
  preserved.
- Guarded imports must remain testable outside Anki.
- A manual GUI smoke test must be performed before claiming full validation.
- Do not bump `human_version` without an explicit release request.

## Out of scope

- We are NOT changing the server API or database.
- We are NOT changing archive or restore semantics.
- We are NOT adding progress feedback for the audio-generation phase in this
  change; whether the repo-wide convention requires that follow-up is an open
  question.
- We are NOT redesigning the sync options dialog or adding configuration.
- We are NOT publishing a release or changing the add-on version.

## Decisions

- Archive progress is count-based (`done`/`total`), using archived-entry
  counts rather than an indeterminate phase indicator.
- The archive indicator is shown only when the server returns archive data;
  a 404 fallback does not show it.
- `AGENTS.md` records the repo-wide counter-based progress convention for
  Anki sync actions.

## Open questions

- Does the repo-wide counter-based convention require this change to also
  update the audio and migration phases, or are those separate follow-ups?

## Source

- Conversation with Michal Pawlicki, 2026-12-31.
