# Spec: Counter-based progress during Anki sync

From: `intent.md` (2026-12-31) · Status: approved

## Acceptance criteria

Each criterion is independently checkable; validate-change walks this list
with Pass/Fail and evidence.

- AC1 — **Given** the archive endpoint returns a non-404 payload containing
  archive entries, **When** the first archived page is received, **Then** the
  sync emits an archive-specific `on_progress(done, total, label)` event with
  count-based archived-entry progress, and the existing progress UI displays
  that count-based phase. No archive indicator is emitted before data arrives
  or for a 404 response.
- AC2 — **Given** the server returns an archived payload, **When** archive and
  restore signals are applied to the collection, **Then** the archive-check
  phase remains represented by count-based progress until that local
  processing is complete, and the existing archive result counts are
  unchanged.
- AC3 — **Given** an old server returns HTTP 404 for the archive endpoint,
  **When** the sync handles that response, **Then** no archive progress
  indicator is shown, the existing fallback is preserved, sync continues, the
  archive result remains zeroed, and no archive failure is invented.
- AC4 — **Given** legacy data exists and a migration work count has been
  defined, **When** migration starts and runs, **Then** the sync emits
  migration-specific count-based progress before and during migration without
  changing migration behavior.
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
- AC9 — **Given** the archive endpoint returns multiple pages or an empty
  payload, **When** the archive check runs, **Then** the existing paging and
  archive-processing behavior is preserved while count-based progress events
  do not duplicate or drop archive entries. An empty payload has no archive
  work to count and does not produce an archive indicator.

## Technical requirements

Mapped to exact existing files.

- Extend the archive retrieval path with an optional progress callback that
  reports retrieved archived entries against the server-reported total, and
  pass that callback from the archive phase — `sync.py` (`pull_archived_all()`
  and `sync_all()`).
- Emit archive-phase progress only when archive data is returned; preserve
  the existing archive HTTP functions, paging semantics, response shape,
  authentication, error handling, and 404 fallback — `sync.py`.
- Add count-based migration progress through the existing `PHASE_MIGRATION`
  callback path, using the migration work-count model resolved from the open
  technical question; do not change migration operations — `sync.py`
  (`sync_all()` and `migrate_collection()`).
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
- Empty archived payload: preserve the existing behavior and show no archive
  indicator because there is no countable archive work.
- Multi-page archived payload: preserve first-page `sets`/`tombstones` and
  accumulated `words` semantics while reporting retrieved/total counts.
- Archive request failure: retain the existing non-fatal failure recording and
  continue to audio; token errors must still propagate.
- Clean collection: emit no migration label and preserve the existing flow.
- No pending audio work: make no audio request and invent no audio progress.
- Migration without a meaningful existing count: use the agreed count model
  from the open technical question rather than leaving an unexplained pause.
- Qt automatic close/reset at 100%: accepted; no special add-on handling is
  required.

## Flagged concerns

- Migration does not currently have a single obvious work count. The counter's
  `total` must be defined before implementation; using an arbitrary count
  would make the progress misleading.

## Open technical questions

1. What concrete work items should form the migration counter's `total` (for
   example legacy decks, notes, media files, or migration steps), and can that
   total be computed without changing migration behavior?

## Resolved decisions

1. Archive, audio, and migration progress are included; all use count-based
   `done`/`total` progress when work is counted.
2. The archive indicator is shown only when archive data is returned; 404 and
   empty-payload cases do not show it.
3. Qt automatic close/reset behavior is accepted; disabling it is not required.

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
- The migration counting model remains an explicit open technical question.
