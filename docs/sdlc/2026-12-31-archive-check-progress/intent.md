# Intent: Show counter-based progress during Anki sync

Author: Michal Pawlicki · Date: 2026-12-31 · Status: approved

## Problem

While testing the add-on, Michal saw the migration feedback and the synced
cards, followed by an unexplained quiet interval before the audio phase and
summary. The archive check runs between those phases, but the user is not
told that Anki is checking archived or restored notes. The user cannot tell
whether the sync is still working or has stalled. The same lack of clear
progress feedback can affect migration and audio work.

## Proposed outcome

After this change, a user running a sync sees count-based progress
(`done`/`total`) for migration when legacy data exists, for the archive check
when archive data is returned, and for audio when audio work is pending,
alongside the existing notes progress. The archive indicator does not appear
for a 404 fallback or an empty archive result. Qt may close or reset the
progress dialog automatically; that behavior is accepted and does not need to
be changed.

## Affected parts of the app

- The Anki add-on's sync progress UI.
- The existing migration, archive-check, and audio phases of synchronization.
- Unit tests and the local real-Anki regression check for the progress
  behavior.
- The repository agent instructions, which record the counter-based sync
  progress convention.

## Constraints

- Anki 2.1.50+ compatibility and public Anki APIs only.
- Python standard library and PyQt only; no new dependencies.
- Existing HTTPS and bearer-token handling must remain unchanged, and the
  token must never be logged or exposed.
- Archive, restore, suspension, deletion, migration, and audio behavior must
  not change; only progress reporting may change.
- Existing notes, cards, media, and old-server fallback behavior must be
  preserved.
- Guarded imports must remain testable outside Anki.
- A manual GUI smoke test must be performed before claiming full validation.
- Do not bump `human_version` without an explicit release request.

## Out of scope

- We are NOT changing the server API or database.
- We are NOT changing archive, restore, migration, or audio semantics.
- We are NOT redesigning the sync options dialog or adding configuration.
- We are NOT requiring Qt auto-close or auto-reset to be disabled.
- We are NOT publishing a release or changing the add-on version.

## Decisions

- All Anki sync actions use counter-based progress (`done`/`total`) when work
  is counted; migration, archive, and audio progress are included in this
  change.
- Archive progress uses archived-entry counts rather than an indeterminate
  phase indicator and appears only when archive data is returned.
- `AGENTS.md` records the repo-wide counter-based progress convention.
- Qt automatic close/reset behavior is accepted; no add-on change is required
  to keep the dialog open between phases.

## Open questions

- What concrete work items should form the migration counter's `total` (for
  example legacy decks, notes, media files, or migration steps), and can that
  total be computed without changing migration behavior?

## Source

- Conversation with Michal Pawlicki, 2026-12-31.
