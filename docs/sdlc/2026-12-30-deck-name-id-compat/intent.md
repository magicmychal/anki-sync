# Intent: Support current Anki deck-enumeration results during sync

Author: Michal Pawlicki · Date: 2026-12-30 · Status: approved

## Problem

Sync fails on Anki 26.09.5 with:

> Sync failed: cannot unpack non-iterable DeckNameId object

The failure occurs while the add-on enumerates decks for legacy migration. The
user needs sync to work on the current stable Anki release and the two prior
stable release lines without losing collection data.

## Proposed outcome

After this change, a user syncing on **Anki 26.11, 26.09, or 26.08** can
complete sync without the `DeckNameId` unpacking error. Legacy deck migration
and the existing archive/sync behavior continue to work, with no new data-loss
path.

## Affected parts of the app

- Anki add-on sync logic for deck enumeration and legacy deck migration.
- Automated regression tests using both current and older Anki API result
  shapes.
- Add-on build/package verification.

No server API, dialog UI, configuration, or authentication changes are
indicated by the reported error.

## Constraints

- Compatibility target: **Anki 26.11, 26.09, and 26.08**, including their patch
  releases. The requested target does not itself change the manifest's existing
  minimum-version setting.
- Use public Anki APIs only; no raw SQLite, private backend modules,
  AnkiConnect, helper app, or new dependencies.
- Preserve Python stdlib/PyQt-only add-on operation, bearer-token handling,
  HTTPS, note-shape parity, and the existing archive/delete semantics.
- Do not introduce another destructive migration path or weaken the existing
  filtered-deck and stale-ID protections.

## Out of scope

- Changing the server, UI, archive/restore behavior, or note format.
- Changing `min_point_version` or bumping `human_version` without a separate
  explicit release request.
- Publishing a release as part of this intent.

## Open questions

- None for this intent. Implementation-specific API compatibility details
  belong to the later requirements/research stages.

## Source

- Conversation with Michal Pawlicki, 2026-12-30: screenshot of the sync error
  on Anki 26.09.5 and compatibility target of current stable plus two prior
  stable releases (26.11, 26.09, 26.08).
