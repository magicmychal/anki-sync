# Intent: Explain migrations and report archive results during Anki sync

Author: Michal Pawlicki · Date: 2026-12-30 · Status: draft

## Problem

After installing the new add-on and starting a sync, the interface can appear
blank while collection migrations run before the first progress update. The
user cannot tell whether Anki is working or whether the sync has stalled.

After migration, an old set can remain instead of the expected new set,
indicating that deck migration did not produce the desired deck state.

The sync summary reports archive activity as suspended, unsuspended, and
deleted, but does not clearly tell the user how many notes were archived.

## Proposed outcome

After this change, a user starting a sync sees explicit **migration in
progress** feedback while collection migration runs. The old set is migrated
to the expected new set without losing notes, cards, or media. The final
summary clearly states how many notes were archived, in addition to the
existing restore and deletion information.

## Affected parts of the app

- Anki sync core: collection migration and deck migration.
- Sync progress UI: feedback before and during migration.
- Sync result summary: archived-note reporting.
- Unit tests and the real-Anki regression check.

## Constraints

- Anki 2.1.50+ compatibility; public Anki APIs only.
- Python stdlib and PyQt only; no new dependencies.
- Guard all `aqt` and `anki` imports so modules remain testable outside Anki.
- Nothing is deleted from Anki except the previously approved global
  clear-all tombstone exception. Migration must preserve notes, cards, and
  media.
- HTTPS-only server access and bearer-token handling remain unchanged.
- Note-shape parity with the app remains required.
- Never bump `human_version` without an explicit release request.

## Out of scope

- Server API changes and two-way synchronization.
- New archive features or archive UI redesign.
- Automatic deletion of old decks or other Anki data.
- A release/version bump.

## Open questions

1. Should **Migration in progress** appear only when old-format data is
   detected, or whenever migration checks run on every sync?
2. For the old set, should it be renamed/merged into the new deck while
   preserving all cards, or removed? Removal would require an explicit
   exception to the never-delete invariant. How should a name collision with
   an existing new deck be handled?
3. Should **notes archived** mean unique notes (the current suspended-entry
   count) or cards? Should the existing suspended, unsuspended, and deleted
   labels remain alongside the new archived-note count?

## Source

- Conversation with Michal Pawlicki, 2026-12-30.
