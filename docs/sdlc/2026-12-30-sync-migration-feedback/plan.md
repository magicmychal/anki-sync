# Plan: migration feedback, deck fallback, and archived-note summary

Status: approved

Branch for all implementation commits: `sync-migration-feedback`

Goal: show migration progress only for legacy collections, migrate old decks
safely with the approved destructive fallback, and report unique archived
notes in the sync summary.

Spec: `docs/sdlc/2026-12-30-sync-migration-feedback/spec.md` (approved)
Research: `docs/sdlc/2026-12-30-sync-migration-feedback/research.md` (approved,
ADR-1 and ADR-2)

## Global constraints

- Python 3.9+; Python stdlib and PyQt only. No new dependencies.
- Anki 2.1.50+; public Anki APIs only. No raw SQLite, private backend modules,
  AnkiConnect, or unguarded `aqt`/`anki` imports.
- HTTPS and bearer-token handling remain unchanged; never log or expose the
  token.
- Preserve note-shape parity with the app's `.apkg` export.
- Nothing is deleted except the existing global-tombstone exception and the
  owner-approved old-deck fallback after rename and merge both fail. The
  fallback may delete the old deck's descendants, cards, and orphaned notes;
  it must never delete the target/new deck or unrelated data.
- No config keys, server endpoints, or `manifest.json` `human_version` bump.
- Progress UI continues through the existing main-thread task-manager path.

## Common task cycle

Each task follows RED-GREEN-REFACTOR: write the failing test, run it and watch
it fail, make the minimal implementation, run the targeted test and watch it
pass, refactor if needed, run `python3 -m pytest tests -v`, and commit on
`sync-migration-feedback`. Do not claim a real-Anki result from the fake
collection.

## Task 1 — Add read-only legacy detection and its fake API surface

**Files**

- Modify: `sync.py` near the migration helpers around line 1423.
- Modify: `tests/test_sync.py` `FakeDecks`, `FakeMedia`, and `FakeCollection`
  around lines 175–285; add `LegacyDetectionTests`.

**What changes**

- Add `has_legacy_data(col) -> bool`. It is read-only and returns true when any
  of these exists: notetype `LL Language Stories`, a deck name beginning
  `Language Skill Up::`, a note matching `tag:lls_*`, or a direct media file
  matching `lls_*.mp3`.
- Add `_legacy_media_filenames(col) -> list[str]`: sorted direct children of
  `col.media.dir()` matching `lls_*.mp3`, using `os.listdir`; no file writes.
- Add `_legacy_deck_name_id_pairs(col) -> list[tuple]`: `(name, id)` pairs from
  `col.decks.all_names_and_ids()` filtered by the old prefix. Do not rely on
  the fake-only `decks.names` attribute.
- Extend the fake only with the public surface needed here:
  `all_names_and_ids()`, a temporary-directory-backed `media.dir()` synchronized
  with the existing `files` compatibility dict, and prefix matching for
  `find_notes("tag:lls_*")`. Preserve existing fake methods used by current
  tests.

**Tests**

Add `test_clean_collection_has_no_legacy_data`,
`test_legacy_notetype_is_detected`, `test_legacy_deck_is_detected`,
`test_legacy_tag_is_detected`, `test_legacy_media_is_detected`, and
`test_detection_does_not_mutate_collection`.

**Verify**

`python3 -m pytest tests/test_sync.py -k LegacyDetection -v` — all listed tests
pass; then the full suite passes.

## Task 2 — Show migration progress only when legacy data exists

**Files**

- Modify: `sync.py` `sync_all()` around line 1517.
- Modify: `tests/test_sync.py`; add `MigrationProgressTests`.
- Inspect only: `__init__.py` `update_dialog()` around lines 119–219. Its
  existing callback already displays and escapes labels; no new dialog API is
  needed unless a test demonstrates a rendering gap.

**What changes**

- Add `PHASE_MIGRATION = "Migration in progress…"`.
- Initialize `emit()` and the notes total before migration. Call
  `has_legacy_data(col)` once. When true, emit
  `emit(0, max(notes_total, 1), PHASE_MIGRATION)` immediately before
  `migrate_collection(col)` and emit no other label until migration returns.
  The existing dialog therefore retains the migration label during the
  synchronous migration. When false, emit no migration label and leave the
  existing notes/audio callback flow unchanged.

**Tests**

Add `test_legacy_sync_emits_migration_label_before_migration`,
`test_clean_sync_does_not_emit_migration_label`, and
`test_migration_label_precedes_notes_label`. Use the existing fake opener and
a wrapped migration function to record callback order; do not require a real
UI in unit tests.

**Verify**

`python3 -m pytest tests/test_sync.py -k MigrationProgress -v` — all listed
tests pass; then the full suite passes.

## Task 3 — Implement non-destructive deck rename and merge

**Files**

- Modify: `sync.py` `migrate_decks()` around line 1438 and its private helpers.
- Modify: `tests/test_sync.py` fake deck/card methods; add `DeckMigrationTests`.
- Modify: `tools/anki-addon-check/sync_check.py`; add real-collection
  rename/merge cases.

**What changes**

- Keep `migrate_decks(col)` as the entry point. Resolve old decks through
  `_legacy_deck_name_id_pairs()` and pass a deck object or deck id to
  `col.decks.rename(deck_or_id, new_name)`; never pass a deck-name string.
- Rename only when `col.decks.id_for_name(new_name)` is absent. Prefer the
  shallowest such rename so Anki updates child decks, then re-enumerate.
- For a target-name collision, resolve the existing target with
  `id_for_name()` and merge into it. Add a private `_cards_in_deck(col,
  deck_id)` helper using public `col.find_cards("")` plus
  `col.get_card(card_id).current_deck_id()`; this avoids fragile deck-name
  search quoting. Move the returned IDs with
  `col.set_deck(card_ids=..., deck_id=target_id)`.
- Process remaining collisions deepest-first and re-enumerate after every
  mutation. Never rename or remove the target. A successful merge preserves
  notes, cards, and media; this task does not perform fallback deletion.
- Only normal decks are handled by this algorithm. A filtered deck with the
  old prefix is left untouched and surfaced as unsupported rather than being
  moved or removed by guesswork.

**Tests**

Add `test_rename_uses_deck_id_and_preserves_cards`,
`test_existing_target_merges_cards_without_duplicate`,
`test_nested_decks_are_migrated_without_orphaning`, and
`test_unrelated_deck_is_untouched`. Add a real-Anki case for both rename and
target collision to `sync_check.py`.

**Verify**

`python3 -m pytest tests/test_sync.py -k DeckMigration -v` — all listed tests
pass. Then run
`tools/anki-addon-check/.venv/bin/python tools/anki-addon-check/sync_check.py`
(or the documented Anki runtime equivalent); exit 0 and `ALL OK` are required
for the real-collection cases.

## Task 4 — Add the narrowly scoped destructive fallback

**Files**

- Modify: `sync.py` `migrate_decks()` fallback path.
- Modify: `tests/test_sync.py`; add `DeckFallbackTests`.
- Modify: `tools/anki-addon-check/sync_check.py`; add the fallback regression
  case.

**What changes**

- Invoke fallback only after both rename and merge have failed (an exception
  or an unresolved collision after the Task 3 algorithm). Immediately
  revalidate that the old id still belongs to the `Language Skill Up::`
  prefix before removal; a stale id must not cause deletion.
- Call `col.decks.remove([old_id])` only for that old normal deck. As the owner
  explicitly approved, this may remove its descendant decks, cards, and
  orphaned notes. Never remove the target/new deck or unrelated data.
- Do not invoke fallback for notetype, note-tag, media, network, or other
  unrelated migration errors. Surface those errors through the existing sync
  error path.

**Tests**

Add `test_failed_rename_and_merge_removes_only_old_deck`,
`test_fallback_preserves_target_and_unrelated_decks`,
`test_unrelated_migration_error_does_not_remove_deck`, and
`test_stale_old_id_does_not_remove_deck`. The fake removal double must model
the approved destructive scope. Add a real-Anki fallback case with a
test-only injected rename/merge failure; verify the target and an unrelated
deck survive.

**Verify**

`python3 -m pytest tests/test_sync.py -k DeckFallback -v` — all listed tests
pass. Run the real-Anki check and require exit 0/`ALL OK` for the fallback
case. This is the riskiest task and must not be signed off from fake tests
alone.

## Task 5 — Make legacy media migration compatible with Anki 2.1.50

**Files**

- Modify: `sync.py` `migrate_notes_and_media()` around line 1462.
- Modify: `tests/test_sync.py`; add `MediaMigrationTests` using the Task 1
  fake media directory.
- Modify: `tools/anki-addon-check/sync_check.py`; add a real media migration
  case.

**What changes**

- Reuse `_legacy_media_filenames()`; do not use `media.files()` or
  `media.read_data()`.
- Read each old file with stdlib `open()` on a path under `col.media.dir()` and
  write the `ga_` counterpart with `col.media.write_data()`. Keep the old file
  during ordinary media migration, consistent with the never-delete rule.
- Preserve the existing Audio-field reference update. If the destination
  already exists, leave it untouched and do not create a renamed `_2` duplicate;
  skip that write rather than risking existing media.
- Media errors do not trigger deck fallback and do not broaden the deletion
  exception.

**Tests**

Add `test_legacy_media_is_copied_without_deleting_old`,
`test_existing_destination_is_not_overwritten`, and
`test_media_migration_uses_public_2_1_50_surface`. Add a real-Anki case that
creates `lls_*.mp3` in `col.media.dir()` and verifies the `ga_` copy.

**Verify**

`python3 -m pytest tests/test_sync.py -k MediaMigration -v` — all listed tests
pass. Run the real-Anki check and require exit 0/`ALL OK` for the media case.

## Task 6 — Add unique archived-note counting and summary output

**Files**

- Modify: `sync.py` `apply_archive_signal()` around line 936.
- Modify: `sync.py` archive initialization/merge in `sync_all()` around lines
  1600–1640.
- Modify: `sync.py` `result_message()` around line 296.
- Modify: `tests/test_sync.py` `ApplyArchiveSignalTests`,
  `SyncAllArchiveTests`, and `ResultMessageArchiveTests`; update exact archive
  result-dict expectations.

**What changes**

- Add `archived_notes` to the archive result. Change the internal
  `_suspend_by_entry_id(entry_id)` helper to return a set of note ids suspended
  (currently the single matched note; do not alter lookup or suspension
  scope). `apply_archive_signal()` aggregates those sets and returns the
  existing `suspended`, `deleted`, and `skipped` fields plus `archived_notes`:
  the size of the unique-note set for archive words/set tombstones. Multiple
  cards on one note contribute one; duplicate archive entries for the same
  note contribute one. Global tombstone deletions remain counted only as
  `deleted`, and restores remain `unsuspended`.
- Initialize and merge `archived_notes` in `sync_all()`; an archived-endpoint
  404 leaves it zero. Preserve the existing result fields and their behavior.
- `result_message()` reads `archive.get("archived_notes")` and adds
  `N notes archived` only when non-zero, alongside the existing suspended,
  unsuspended, and deleted labels. Missing the field on older result objects
  is safe and invents no count.

**Tests**

Add `test_archived_note_with_multiple_cards_counts_once`,
`test_multiple_archived_notes_count_unique_notes`,
`test_duplicate_archive_entries_count_note_once`,
`test_zero_archived_notes_omits_label`,
`test_old_result_without_archived_notes_is_compatible`, and
`test_existing_archive_labels_remain`.

**Verify**

`python3 -m pytest tests/test_sync.py -k 'Archive or ResultMessage' -v` — all
listed tests pass; then the full suite passes.

## Task 7 — Run the verification ladder and record validation

**Files**

- Create: `docs/sdlc/2026-12-30-sync-migration-feedback/validation.md`.
- Update the plan's done-vs-plan section with actual results.

**What changes**

- Run `python3 -m pytest tests -v` and require exit 0/all tests passing.
- Run `bash build.sh` and require exit 0 plus the expected
  `dist/genau-academy-sync.ankiaddon` package.
- Run the real-Anki check with the documented command/runtime and require
  exit 0/`ALL OK` when the wheel/runtime is available. If it cannot run, record
  it as pending rather than passing.
- Perform the manual Anki smoke test on a throwaway collection: legacy sync
  shows the migration label; clean sync does not; rename/merge and the approved
  fallback behave as specified; the summary shows unique archived notes.
- Map AC1–AC8 to evidence and record the security checklist honestly. Do not
  bump `human_version` or publish a release in this plan.

## AC coverage

| Acceptance criteria | Tasks |
|---|---|
| AC1–AC2: conditional migration feedback | 1, 2 |
| AC3: rename/merge preserves data | 3 |
| AC4: approved destructive fallback | 4 |
| AC5: unrelated errors do not trigger fallback | 3, 4, 5 |
| AC6–AC8: unique archived-note summary and compatibility | 6 |

## What this could break

- The migration runs before the first normal network progress event; a
  non-read-only detector or an unconditional label would regress clean syncs.
- Deck removal is destructive in real Anki, including child decks and
  orphaned notes. Fake tests cannot prove backend behavior; Task 4 requires a
  real-collection regression case and stale-id protection.
- Hierarchical/target collisions and filtered decks can cause data loss if
  processed in the wrong order. The plan deliberately does not guess at
  filtered-deck migration.
- Media filesystem behavior and `write_data()` collision handling differ from
  the in-memory fake. Existing destination files must not be overwritten.
- Adding `archived_notes` changes exact result dictionaries; older callers
  must remain safe through `.get()`, and existing archive labels must not be
  replaced.
- UI updates must remain on the existing main-thread path; calling Qt
  directly from the background migration would be unsafe.

## Riskiest step and deliberate non-choices

**Riskiest step:** Task 4, because it is the only new destructive path. It is
isolated after non-destructive rename/merge tests and requires real-Anki
verification before sign-off.

**Deliberate non-choices:** no new dependencies or configuration; no raw SQL
or private APIs; no migration label for clean collections; no filtered-deck
migration guesswork; no deletion of old media during ordinary media
migration; no change to existing suspended/unsuspended/deleted semantics;
`archived_notes` counts unique suspended notes, not deleted notes; no version
bump or release.

## Verification plan

1. Targeted RED-GREEN tests for every task.
2. `python3 -m pytest tests -v` — exit 0/all passing.
3. `bash build.sh` — exit 0 and valid `.ankiaddon`.
4. Real-Anki `tools/anki-addon-check/sync_check.py` — exit 0/`ALL OK` when the
   documented runtime is available.
5. Manual throwaway-collection Anki smoke test — record actual evidence in
   `validation.md`; leave it pending if not performed.

## Done vs plan

- **Task 1 — as planned:** read-only legacy detection and fake public API
  surface (`89586e2`). A later verification fix made the fake notetype registry
  idempotent (`c271a7c`).
- **Task 2 — as planned:** conditional migration progress (`3335697`).
- **Task 3 — implemented with review hardening:** ID-based rename/merge,
  nested/collision tests, and real-Anki cases 8–9 (`d0d5166`). Filtered or
  blocked subtrees now return structured issues and remain untouched; parent
  blocks are reported accurately (`622859a`).
- **Task 4 — implemented with safety clarification:** fallback is limited to
  an attempted target-collision merge failing with `SyncError` or
  `RuntimeError`; rename-only and API/programming errors surface without
  deletion (`e1f8366`, `622859a`). The original rename-only deletion test was
  replaced by `test_rename_failure_without_target_does_not_remove_deck`, with
  additional merge/API-error and filtered-descendant regressions. Real-Anki
  case 10 was added but not run.
- **Task 5 — as planned with review hardening:** Anki 2.1.50 media directory /
  stdlib reads / `write_data()`, plus a disk-existence check, `note.keys()`,
  targeted Audio-tag rewriting, and `save_model()` persistence (`439b154`,
  `622859a`). Real-Anki case 11 was added but not run.
- **Task 6 — as planned:** unique `archived_notes` aggregation and summary
  output (`affee7e`).
- **Task 7 — verification recorded:** unit suite **209 passed**; `bash build.sh`
  passed and produced a valid six-file `.ankiaddon`. The real-Anki automated
  check is **PENDING** because the official wheel/runtime is unavailable, and
  the manual throwaway-collection smoke test is **PENDING**. See
  `validation.md`; the implementation itself did not bump `human_version` or
  publish a release (see the explicit release update below).

No approved product requirement was changed by the review corrections; they
narrow destructive behavior to the approved safety constraints and make the
filtered/blocked state visible instead of silently skipping it.

## Release update

After implementation, the owner explicitly requested a patch-version bump and
a pull request. `manifest.json` `human_version` is now **`1.6.1`** (from
`1.6.0`). This is an explicit release-request exception to the plan's original
no-bump scope; no GitHub release has been published by this PR.
