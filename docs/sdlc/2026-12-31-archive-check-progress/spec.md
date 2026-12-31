# Spec: Counter-based progress during Anki sync

From: `intent.md` (2026-12-31) · Status: approved

## Acceptance criteria

Each criterion is independently checkable; validate-change walks this list
with Pass/Fail and evidence.

- AC1 — **Given** the archive endpoint returns a non-404 payload containing
  archived words or tombstones, **When** the first archived page is received,
  **Then** the sync emits an archive-specific `on_progress(done, total, label)`
  event with count-based progress. `total` is the server word total plus the
  number of tombstones on the first page (or the single response's counts
  when no server total is supplied); retrieval events count accumulated
  words, and completion after local processing includes the tombstones. The
  existing progress UI displays that count-based phase. No archive indicator
  is emitted before data arrives, for a 404 response, or when both words and
  tombstones are empty.
- AC2 — **Given** the server returns an archived payload, **When** archive and
  restore signals are applied to the collection, **Then** the archive-check
  phase remains represented by count-based progress until that local
  processing is complete; the completion event includes tombstones, and the
  existing archive result counts are unchanged.
- AC3 — **Given** an old server returns HTTP 404 for the archive endpoint,
  **When** the sync handles that response, **Then** no archive progress
  indicator is shown, the existing fallback is preserved, sync continues, the
  archive result remains zeroed, and no archive failure is invented.
- AC4 — **Given** legacy data exists, **When** migration starts and runs,
  **Then** the sync emits migration-specific count-based progress using the
  approved four-phase counter (notetype, decks, notes, media) before and
  during migration without changing migration behavior.
- AC5 — **Given** no legacy data exists, **When** a sync runs, **Then** no
  migration progress label is emitted and the existing clean-sync flow is
  preserved.
- AC6 — **Given** audio work is pending and its total is known, **When** the
  audio phase requests or writes audio, **Then** the sync emits
  audio-specific count-based progress before each audio request and during
  audio writes, while preserving existing audio requests, retries, and
  results.
- AC7 — **Given** archived words, restored notes, or tombstones are present,
  **When** a sync runs, **Then** the existing suspend, unsuspend, and approved
  global-deletion behavior and unique archived-note count remain unchanged.
- AC8 — **Given** any sync phase reports progress, **When** its label is
  rendered by the add-on, **Then** the label is escaped, contains no bearer
  token or server error details, and is delivered through the existing
  main-thread progress path.
- AC9 — **Given** the archive endpoint returns multiple pages, an empty
  payload, or a tombstone-only payload, **When** the archive check runs, **Then**
  the existing paging and archive-processing behavior is preserved while
  count-based progress events do not duplicate or drop archive entries.
  First-page tombstones are included once in the total and are not duplicated
  on later pages. When both words and tombstones are empty, no archive
  indicator is produced.

## Technical requirements

Mapped to exact existing files.

- Extend the archive retrieval path with an optional progress callback that
  reports accumulated archived words against a combined total of the server
  word total plus first-page tombstones (or the single response's counts when
  no server total is supplied), and pass that callback from the archive phase
  — `sync.py` (`pull_archived_all()` and `sync_all()`).
- After local archive/restore processing, emit a completion event whose
  `done` value includes those tombstones; do not change archive mutations —
  `sync.py` (`sync_all()`).
- Emit archive-phase progress only when words or tombstones are returned;
  preserve the existing archive HTTP functions, paging semantics, response
  shape, authentication, error handling, and 404 fallback — `sync.py`.
- Add count-based migration progress through the existing `PHASE_MIGRATION`
  callback path using ADR-1's four fixed phases (notetype, decks, notes,
  media), with `done` advancing from 0 to 4; do not change migration
  operations — `sync.py` (`sync_all()` and `migrate_collection()`).
- Emit audio progress with the existing `audio_done`/`audio_total` values
  before each audio request and during audio writes; preserve audio retries,
  errors, media writes, and result fields — `sync.py` (`sync_all()` and
  `sync_audio()`).
- Preserve archive collection mutations and result fields; only progress
  reporting may change — `sync.py` (`apply_archive_signal()` and
  `unsuspend_restored()`).
- Render migration, archive, and audio labels through the existing progress
  dialog and main-thread callback, retaining HTML escaping and the existing
  `done`/`total` values — `__init__.py` (`update_dialog()` and the existing
  `QProgressDialog` path).
- Accept Qt automatic close/reset behavior; no change to `setAutoClose()` or
  `setAutoReset()` is required — `__init__.py`.
- Record the repo-wide counter-based sync progress convention — `AGENTS.md`.
- Add fake-opener/collection tests for count-based event ordering and values,
  migration and audio labels, no archive indicator on 404 or empty payload,
  paged payloads, and preservation of existing behavior — `tests/test_sync.py`
  (the existing migration, progress, audio, and archive test classes).
- Extend the local real-Anki regression check with migration, archive, and
  audio progress evidence where the harness can observe it; do not treat
  fake-collection tests as a manual GUI smoke test —
  `tools/anki-addon-check/sync_check.py`.
- No changes are required to `dialog.py`, `config.json`, `manifest.json`,
  `build.sh`, or `.github/workflows/ci.yml`.

## API changes

- Server endpoints: **none**. The existing
  `GET /api/anki-sync/archived` request and `{sets, words, tombstones, total}`
  response shape remain unchanged.
- Anki APIs: **none new**. Existing public collection, scheduler, note, and
  GUI APIs remain in use.

## Config changes

- None. No new `config.json` key and no sync-options dialog setting.

## Anki specifics

- Minimum Anki version remains `min_point_version: 50` in `manifest.json`.
- Sync remains in the existing background task with collection access
  serialized by `mw.taskman`; progress updates remain marshalled through
  `mw.taskman.run_on_main`.
- The existing public archive APIs (`col.sched.suspend_cards()`,
  `col.sched.unsuspend_cards()`, and `col.remove_notes()`) are unchanged.
- Qt automatic close/reset behavior is accepted. The add-on does not need to
  disable `autoClose` or `autoReset` for this change.

## Build and packaging impact

- `build.sh`: no changes; the same six root files are packaged.
- `manifest.json`: no `human_version` bump; it remains `1.6.1` unless the owner
  explicitly requests a release later.
- No new package files. Tests and `tools/` remain excluded from the
  `.ankiaddon`.

## Security considerations

- Bearer-token handling and HTTPS enforcement are unchanged; the token is
  never logged or included in progress labels or error messages.
- Existing response validation and entry-ID sanitization remain unchanged.
- Phase labels are fixed add-on text; any dynamic text must continue to be
  HTML-escaped.

## Edge cases

- Old server/404: preserve the existing silent archive fallback and zeroed
  result, and show no archive indicator.
- Empty archived payload: when both `words` and `tombstones` are empty,
  preserve the existing behavior and show no archive indicator because there
  is no countable archive work.
- Tombstone-only payload: show count-based archive progress using the
  tombstone count and complete it after local archive processing.
- Multi-page archived payload: preserve first-page `sets`/`tombstones` and
  accumulated `words` semantics while reporting retrieved-word counts against
  the combined total; later pages must not duplicate first-page tombstones.
- Archive request failure: retain the existing non-fatal failure recording and
  continue to audio; token errors must still propagate.
- Clean collection: emit no migration label and preserve the existing flow.
- No pending audio work: make no audio request and invent no audio progress.
- Migration progress uses ADR-1's fixed four-phase counter; no legacy-item
  pre-scan is required and no indeterminate pause is introduced.
- Qt automatic close/reset at 100%: accepted; no special add-on handling is
  required.

## Flagged concerns

- None.

## Open technical questions

- None. ADR-1 resolves the migration counter model as four fixed phases.

## Resolved decisions

1. Archive, audio, and migration progress are included; all use count-based
   `done`/`total` progress when work is counted.
2. The archive indicator is shown only when archive data is returned; 404 and
   empty-payload cases do not show it.
3. Qt automatic close/reset behavior is accepted; disabling it is not required.
4. The archive counter includes archived words and first-page tombstones;
   its total is the server word total plus the tombstone count, with
   completion after local archive processing.
5. Migration uses ADR-1's fixed four-phase counter (notetype, decks, notes,
   media), with `done` advancing from 0 to 4.

## Traceability check

- The intent's unexplained archive-check pause maps to AC1–AC3 and the
  `sync.py`/`__init__.py` archive progress requirements.
- The expanded counter-based requirement maps to AC4–AC6 and the migration,
  archive, and audio technical requirements.
- The intent's archive-behavior constraints map to AC7 and the unchanged
  API/result requirements.
- The intent's testing and real-Anki constraints map to AC9 and the test and
  `tools/anki-addon-check/sync_check.py` requirements.
- The new `AGENTS.md` rule is recorded in Technical requirements and now
  explicitly includes migration and audio.
- Qt auto-close is recorded as an accepted decision, not an unresolved
  requirement.
- The migration counting model is resolved by approved ADR-1 and mapped to
  AC4 and the migration technical requirement.
