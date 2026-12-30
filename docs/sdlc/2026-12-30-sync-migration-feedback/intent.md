# Intent: Explain migrations and report archive results during Anki sync

Author: Michal Pawlicki · Date: 2026-12-30 · Status: approved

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
progress** feedback only when old-format data is detected. The old set is
renamed or merged into the expected new set whenever possible, preserving
notes, cards, and media. If renaming cannot be completed, the old set is
removed only as the owner-approved fallback exception; the new set and
unrelated data are preserved. The final summary clearly states the archived
count, in addition to the existing restore and deletion information.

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
  clear-all tombstone exception and the owner-approved old-set fallback after
  a failed rename. The fallback must not delete the new set or unrelated data;
  rename-first migration must preserve notes, cards, and media.
- HTTPS-only server access and bearer-token handling remain unchanged.
- Note-shape parity with the app remains required.
- Never bump `human_version` without an explicit release request.

## Out of scope

- Server API changes and two-way synchronization.
- New archive features or archive UI redesign.
- Deletion of new decks or unrelated Anki data.
- A release/version bump.

## Decisions

- Show **Migration in progress** only when old-format data is detected.
- Rename or merge the old set into the new set whenever possible. If renaming
  cannot be completed, remove the old set only as the owner-approved fallback
  exception; never delete the new set or unrelated data.
- Report the archived count as **unique notes**, while retaining the existing
  suspended, unsuspended, and deleted labels.

## Open questions

None.

## Source

- Conversation with Michal Pawlicki, 2026-12-30.
