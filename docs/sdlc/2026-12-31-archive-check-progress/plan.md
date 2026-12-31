# Plan: Counter-based progress during Anki sync

Status: approved

Branch: `fix/deck-name-id-compat` (the active branch; do not switch branches
for this plan)

Goal: Add count-based progress to migration, archive, and audio synchronization
without changing collection, server, or result behavior.

Spec: `docs/sdlc/2026-12-31-archive-check-progress/spec.md` (approved)
Research: `docs/sdlc/2026-12-31-archive-check-progress/research.md` (approved;
ADR-1 selects four fixed migration phases)

## Global constraints

- Anki 2.1.50+ compatibility; `manifest.json` `min_point_version` remains `50`.
- Python standard library and PyQt only; no new dependencies.
- Public Anki APIs only; no raw SQLite or private Anki modules.
- Existing HTTPS and bearer-token handling remain unchanged; never log or
  expose the token.
- No server endpoint, response-shape, configuration, or archive/migration/audio
  semantic changes.
- Preserve notes, cards, media, archive results, retries, old-server fallbacks,
  and existing notes-phase behavior.
- Qt automatic close/reset is accepted; do not disable `autoClose` or
  `autoReset` for this change.
- Do not bump `human_version` or publish a release without an explicit request.

## Common task cycle

For every task: write the focused failing test, run it and observe the expected
failure, make the minimal implementation, run the focused test and observe it
pass, run `python3 -m pytest tests -v`, and commit on the active branch. Commit
messages reference `docs/sdlc/2026-12-31-archive-check-progress/` and include
the Mistral Vibe trailer required by the repository.

## Task 1 — Add phase-aware counter units

**Files**

- Modify: `sync.py` near the phase constants around lines 1367–1374.
- Modify: `__init__.py` `update_dialog()` around lines 141–150.
- Modify: `tests/test_sync.py` near `ProgressTrackerTests` around line 2804.

**What changes**

- Add `PHASE_ARCHIVE = "Checking archive changes…"` beside the existing phase
  labels.
- Add internal `sync._progress_unit(label)` returning:
  - `"phases"` for `PHASE_MIGRATION`;
  - `"entries"` for `PHASE_ARCHIVE`;
  - `"cards"` for every other label, preserving the existing notes/audio text.
- Change the progress-dialog suffix to include `sync._progress_unit(label)`
  instead of hard-coded `cards`, while retaining the existing `done`/`total`
  values and HTML escaping.

**Tests**

Add focused assertions for migration, archive, notes, audio, and unknown
labels. The dialog itself remains the existing main-thread `QProgressDialog`
path; no Qt behavior change is made.

**Verify**

`python3 -m pytest tests/test_sync.py -k 'Progress or DialogImport' -v` passes,
then the full suite passes.

## Task 2 — Add archive retrieval counting

**Files**

- Modify: `sync.py` `pull_archived_all()` around lines 517–557.
- Modify: `tests/test_sync.py` `PullArchivedTests` around line 3072.

**What changes**

- Add private `_archive_total(payload)` returning the server word `total` plus
  `len(payload.get("tombstones") or [])`; when `total` is absent, use the
  current accumulated word count instead. Do not change the returned payload's
  existing `total` field.
- Extend the signature to:
  `pull_archived_all(server_url, token, timeout=120, opener=None, addon_version=None, set_id=None, page_size=200, on_progress=None)`.
- The optional callback has signature `on_progress(done, total)`. After the
  first response and after each nonempty subsequent word page, call it with
  `done = len(accumulated_words)` and `total = _archive_total(current_payload)`.
- Call it only when words or tombstones were returned. Do not call it for a
  404, an empty words+tombstones payload, or a later empty page. Preserve the
  existing first-page-only `sets`/`tombstones` and accumulated-words paging
  rules.

**Tests**

Cover single-page words+tombstones, multi-page words with first-page
tombstones, tombstone-only, empty, 404, and missing-server-total cases. Assert
exact callback values and that no entries are duplicated or dropped.

**Verify**

`python3 -m pytest tests/test_sync.py -k PullArchived -v` passes, then the full
suite passes.

## Task 3 — Integrate archive phase progress

**Files**

- Modify: `sync.py` `sync_all()` archive phase around lines 1843–1868.
- Modify: `tests/test_sync.py` `SyncAllArchiveTests` around line 3598.

**What changes**

- Pass an archive callback to `pull_archived_all()` that adapts its
  `(done, total)` values to `emit(done, total, PHASE_ARCHIVE)`.
- After `apply_archive_signal()` and `unsuspend_restored()` complete, emit a
  final archive event with `done = len(words) + len(tombstones)` and
  `total = _archive_total(archived_payload)`, but only when words or
  tombstones were returned. Place this before the `if not pending` return so
  archive-only syncs also complete visibly.
- Never force `done = total` when the existing paging path returns a partial
  payload; use the actual accumulated counts. Preserve archive mutations,
  result fields, token errors, SyncError handling, and 404 fallback.

**Tests**

Cover event ordering around archive application, normal words+tombstones
completion, tombstone-only completion, empty/404 no-event behavior, and a
partial-payload control. Existing archive result tests must remain unchanged
and pass.

**Verify**

`python3 -m pytest tests/test_sync.py -k SyncAllArchive -v` passes, then the
full suite passes.

## Task 4 — Emit audio progress before every request attempt

**Files**

- Modify: `sync.py` audio loop in `sync_all()` around lines 1870–1906.
- Modify: `tests/test_sync.py` `NotesFirstSyncAllTests` around line 2386.

**What changes**

- Wrap the callable passed to `_retry_once()` so every actual `pull_audio()`
  attempt, including a retry, emits
  `emit(audio_done, audio_total, PHASE_AUDIO)` immediately before the request.
- Keep the existing per-item `sync_audio()` callback and post-request/error
  events. Preserve cumulative `audio_done`/`audio_total` across decks and
  chunks, retry behavior, media writes, skipped counts, and result fields.
- Make no audio request or progress event when there is no pending audio work.

**Tests**

Use a recording opener plus an `on_progress` collector to assert that the
first audio event precedes the first audio HTTP call, values are monotonic and
end at the exact total, retries also emit before each attempt, and an unchanged
re-sync emits no audio events.

**Verify**

`python3 -m pytest tests/test_sync.py -k NotesFirstSyncAll -v` passes, then the
full suite passes.

## Task 5 — Separate note and media migration helpers without behavior changes

**Files**

- Modify: `sync.py` `migrate_notes_and_media()` around lines 1702–1733.
- Modify: `tests/test_sync.py` `MediaMigrationTests` around line 556 and the
  existing migration tests.

**What changes**

- Extract the existing note-tag/Audio-reference loop into `migrate_notes(col)`
  and the existing media-copy loop into `migrate_media(col)`, preserving their
  order and operations exactly.
- Keep `migrate_notes_and_media(col)` as a compatibility wrapper that calls
  `migrate_notes(col)` and then `migrate_media(col)`; existing direct callers
  must continue to work.
- Do not add progress callbacks in this task and do not change migration
  results or error behavior.

**Tests**

Run the existing note/media migration tests and add a focused wrapper/order
control if needed. The full suite must remain green.

**Verify**

`python3 -m pytest tests/test_sync.py -k 'MediaMigration or DeckMigration or DeckFallback' -v` passes, then the full suite passes.

## Task 6 — Add fixed-phase migration progress

**Files**

- Modify: `sync.py` `migrate_collection()` around lines 1735–1740 and the
  migration block in `sync_all()` around lines 1779–1787.
- Modify: `tests/test_sync.py` `MigrationProgressTests` around line 1756.

**What changes**

- Extend the signature to `migrate_collection(col, on_progress=None)`. Call
  `migrate_notetype(col)`, `migrate_decks(col)`, `migrate_notes(col)`, and
  `migrate_media(col)` in that existing order, invoking `on_progress(1, 4)`,
  `(2, 4)`, `(3, 4)`, and `(4, 4)` after each successful phase. A `None`
  callback preserves the existing direct-call behavior.
- In `sync_all()`, detect legacy data once. When legacy data and an
  `on_progress` caller are present, emit `(0, 4, PHASE_MIGRATION)` before
  migration and pass an adapter to `migrate_collection()`; otherwise retain the
  existing no-migration-event call path. Preserve migration issues, exceptions,
  and collection behavior.
- Update the `MigrationProgressTests._run_with_events()` wrapper to accept and
  forward the optional callback; update old total expectations to the approved
  four-phase model.

**Tests**

Assert the exact legacy sequence `(0,4) → (1,4) → (2,4) → (3,4) → (4,4)` with
`PHASE_MIGRATION`, no migration events for a clean collection, and no false
final event when migration raises. Existing deck/media tests must remain green.

**Verify**

`python3 -m pytest tests/test_sync.py -k MigrationProgress -v` passes, then the
full suite passes.

## Task 7 — Extend the real-Anki regression harness

**Files**

- Modify: `tools/anki-addon-check/sync_check.py` (the existing notes-first audio
  case and a focused archive/migration case).

**What changes**

- In the existing audio case, capture `sync_all()` progress and the audio
  request markers; assert the first `PHASE_AUDIO` event precedes the first
  audio HTTP call and the final audio event is `(2, 2)` for the two existing
  sentence entries.
- Add a focused real-collection archive case using the existing collection
  helpers: create notes tagged `ga_archive_word` and `ga_delete_me`, and use a
  custom opener with an empty glossary/sets response plus archived payload
  `words=[{"id": "archive_word"}]`,
  `tombstones=[{"entryId": "delete_me", "scope": "global"}]`, and
  `total=1`. Assert `PHASE_ARCHIVE` retrieval `(1, 2)` and completion `(2, 2)`,
  one suspended archived note, and one deleted tombstoned note.
- In a fresh legacy collection, call `migrate_collection()` with a progress
  callback and assert `[(1, 4), (2, 4), (3, 4), (4, 4)]`, while preserving the
  existing rename/merge/media assertions.
- Do not change the harness's old-server 404 fallback or use private Anki APIs.

**Verify**

Run the documented official-wheel real-Anki check from
`tools/anki-addon-check/README.md`; exit `0` and `ALL OK` are required. Record
the exact Anki package version and output in validation.

## Task 8 — Run the full verification ladder and record evidence

**Files**

- Create: `docs/sdlc/2026-12-31-archive-check-progress/validation.md` during
  validate-change with actual results only.
- Generated output: `dist/genau-academy-sync.ankiaddon` (not a source change).

**What changes**

- Run `python3 -m pytest tests -v` and require exit `0`.
- Run the real-Anki harness required by Task 7 and record exact versions/results.
- Run `bash build.sh`; require the expected `genau-academy-sync.ankiaddon`
  package and unchanged manifest metadata.
- Install the package in a throwaway Anki collection and perform the manual GUI
  smoke test: legacy and clean syncs, archive words and tombstones, audio
  pending/unchanged runs, phase labels/units, and accepted Qt auto-close
  behavior. Record actual evidence; do not mark the manual check passed without
  performing it.

**Verify**

All automated checks pass and `validation.md` distinguishes automated evidence
from the manual GUI result. No version bump or release is performed.

## What this could break

- **Archive counting:** the server `total` excludes tombstones; later pages
  repeat first-page tombstones in some responses. The combined total and final
  event must include first-page tombstones exactly once and must not claim
  completion for a partial payload.
- **Migration refactor:** note/media behavior and direct callers of
  `migrate_notes_and_media()` must remain compatible; migration errors must not
  produce a false final progress event.
- **Audio callbacks:** retry wrappers and cumulative `audio_done` values must
  remain correct across decks and chunks; no request or result semantics may
  change.
- **Progress UI:** the existing dialog uses main-thread callbacks and Qt
  auto-close; automated fake-collection tests cannot prove visual behavior.
  The manual GUI smoke test remains required.
- **Packaging:** no new package files or dependencies are expected; verify the
  zip root and unchanged `manifest.json` rather than assuming the build is
  sufficient.

## Riskiest step

Task 3 (archive phase integration) is the riskiest because it combines paged
retrieval, first-page tombstones, partial responses, and final completion
semantics. Tasks 2 and 3 therefore have focused tests for single-page,
multi-page, tombstone-only, empty, 404, and partial-payload cases before the
full suite is trusted.

## Deliberate non-choices

- No item-level migration pre-scan: ADR-1 approved four fixed phases.
- No `__init__.py` Qt auto-close/reset changes: automatic closing is accepted.
- No server API, config, manifest version, build-script, CI, or dependency
  changes.
- No archive indicator for 404 or when both words and tombstones are empty.
- No audio progress when there is no pending audio work.
- No changes to archive collection mutations or result shapes.

## Verification plan

1. Focused RED/GREEN tests for Tasks 1–6, then `python3 -m pytest tests -v`.
2. Real-Anki harness from Task 7 using the documented official-wheel setup.
3. `bash build.sh` and package inspection; the explicit release has
   `human_version: 1.7.0` and `min_point_version: 50`.
4. Manual throwaway-collection Anki GUI smoke test with actual progress and
   archive/audio/migration observations recorded in `validation.md`.

## Spec coverage

| Acceptance criteria | Tasks |
|---|---|
| AC1–AC3, AC7, AC9 | 2, 3, 7, 8 |
| AC4–AC5 | 5, 6, 7, 8 |
| AC6 | 4, 7, 8 |
| AC8 | 1–7 and the manual UI check in Task 8 |

## Done vs plan

- Task 1 — as planned (`f46f4e7`).
- Task 2 — as planned (`e3bd85c`).
- Task 3 — as planned (`a47b959`).
- Task 4 — as planned (`d811728`).
- Task 5 — as planned (`7edb624`).
- Task 6 — as planned (`32dbee0`).
- Task 7 — as planned (`e3b6979`); the real-Anki harness passed on 2.1.50,
  26.09.5, and 26.11.
- Task 8 — as planned; automated checks passed and the owner confirmed the
  manual GUI check works; see `validation.md`.

## Release update

The owner explicitly requested a minor-version release and selected `1.7.0`.
`manifest.json` `human_version` is bumped from `1.6.1` to `1.7.0` as an
explicit release-request exception to the original no-bump scope. CI will
publish `anki-addon-v1.7.0` when the release pull request is merged to `main`.
