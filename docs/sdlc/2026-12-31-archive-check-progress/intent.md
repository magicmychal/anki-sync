# Intent: Show progress during the Anki archive check

Author: Michal Pawlicki · Date: 2026-12-31 · Status: approved

## Problem

While testing the add-on, Michal saw the migration feedback and the synced
cards, followed by an unexplained quiet interval before the audio phase and
summary. The archive check runs between those phases, but the user is not
told that Anki is checking archived or restored notes. The user cannot tell
whether the sync is still working or has stalled.

## Proposed outcome

After this change, a user running a sync sees an explicit archive-check
progress indicator during the archive-check phase. The indicator makes it
clear that Anki is still processing archive and restore signals instead of
leaving an unexplained pause between the cards and audio phases.

## Affected parts of the app

- The Anki add-on's sync progress UI.
- The existing archive-check phase between note synchronization and audio
  synchronization.
- Unit tests and the local real-Anki regression check for the progress
  behavior.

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
- We are NOT adding progress feedback for the audio-generation phase; that
  is a separate concern.
- We are NOT redesigning the sync options dialog or adding configuration.
- We are NOT publishing a release or changing the add-on version.

## Open questions

- Should the archive check use an indeterminate phase indicator or report
  progress as archived entries are retrieved?
- Should the indicator remain visible when an old server returns 404 for the
  archive endpoint, or only when archive data is actually returned?

## Source

- Conversation with Michal Pawlicki, 2026-12-31.
