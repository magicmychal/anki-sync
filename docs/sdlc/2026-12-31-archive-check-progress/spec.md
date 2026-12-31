# Spec: Archive-check progress during Anki sync

From: `intent.md` (2026-12-31) · Status: draft

## Acceptance criteria

Each criterion is independently checkable; validate-change walks this list
with Pass/Fail and evidence.

- AC1 — **Given** the note phase has completed and the sync is about to check
  archive state, **When** the archive-check phase starts, **Then** the sync
  emits an archive-specific `on_progress` event before the archive HTTP
  request, and the existing progress UI displays that phase instead of leaving
  an unexplained pause.
- AC2 — **Given** the server returns an archived payload, **When** archive and
  restore signals are applied to the collection, **Then** the archive-check
  phase remains represented in the progress UI until that local processing is
  complete, and the existing archive result counts are unchanged.
- AC3 — **Given** an old server returns HTTP 404 for the archive endpoint,
  **When** the sync handles that response, **Then** the existing fallback is
  preserved: sync continues, the archive result remains zeroed, and no archive
  failure is invented.
- AC4 — **Given** the archive check has finished, **When** the audio phase
  starts, **Then** the existing audio phase behavior, labels, counts, and
  result shape remain unchanged; this change does not add audio-phase progress
  feedback.
- AC5 — **Given** archived words, restored notes, or tombstones are present,
  **When** a sync runs, **Then** the existing suspend, unsuspend, and approved
  global-deletion behavior and unique archived-note count remain unchanged.
- AC6 — **Given** the archive phase reports progress, **When** its label is
  rendered by the add-on, **Then** the label is escaped, contains no bearer
  token or server error details, and is delivered through the existing
  main-thread progress path.
- AC7 — **Given** the archive endpoint returns multiple pages or an empty
  payload, **When** the archive check runs, **Then** the existing paging and
  archive-processing behavior is preserved while the new progress events do
  not duplicate or drop archive entries.

## Technical requirements

Mapped to exact existing files.

- Emit archive-phase progress through the existing `on_progress(done, total,
  label)` callback at the archive-check boundary and around local archive
  processing — `sync.py` (`sync_all()` and the existing archive phase).
- Preserve the existing archive HTTP functions, paging semantics, response
  shape, authentication, error handling, and 404 fallback — `sync.py`
  (`pull_archived()`, `pull_archived_all()`).
- Preserve archive collection mutations and result fields; only progress
  reporting may change — `sync.py` (`apply_archive_signal()`,
  `unsuspend_restored()`).
- Render the archive-specific label through the existing progress dialog and
  main-thread callback, retaining HTML escaping — `__init__.py`
  (`update_dialog()` and the existing `QProgressDialog` path).
- Ensure the progress dialog remains available across the notes → archive →
  audio phase transition; any Qt auto-close behavior must be verified rather
  than assumed — `__init__.py`.
- Add fake-opener/collection tests for event ordering, the archive label, 404
  fallback, paged payloads, and preservation of existing archive results —
  `tests/test_sync.py` (the existing archive and progress test classes).
- Extend the local real-Anki regression check with archive-phase progress
  evidence where the harness can observe it; do not treat fake-collection
  tests as a manual GUI smoke test — `tools/anki-addon-check/sync_check.py`.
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
- The progress dialog must not be closed or hidden between the notes, archive,
  and audio phases merely because a phase boundary occurs.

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
- The archive phase label is fixed add-on text; any dynamic text must continue
  to be HTML-escaped.

## Edge cases

- Old server/404: preserve the existing silent archive fallback and zeroed
  result; whether the new indicator remains visible for this short check is an
  open technical question below.
- Empty archived payload: show the archive phase without changing counts or
  collection contents.
- Multi-page archived payload: preserve first-page `sets`/`tombstones` and
  accumulated `words` semantics while reporting progress.
- Archive request failure: retain the existing non-fatal failure recording and
  continue to audio; token errors must still propagate.
- Notes-phase 100% transition: the archive indicator must not be lost because
  the dialog automatically closes or resets.

## Flagged concerns

- The intent leaves the visual presentation (indeterminate versus
  count-based) and old-server 404 visibility unresolved. They must be decided
  before implementation rather than silently guessed.
- The existing `QProgressDialog` does not explicitly disable Qt auto-close.
  A real-GUI check is needed to confirm whether the notes phase can hide the
  dialog before the archive label appears.

## Open technical questions

1. Should the archive check use an indeterminate phase indicator or report
   progress as archived entries are retrieved?
2. Should the indicator remain visible when an old server returns 404 for the
   archive endpoint, or only when archive data is actually returned?
3. Does the existing Qt progress dialog auto-close at the notes-phase 100%
   transition, and is disabling auto-close required to keep the archive
   indicator visible?

## Traceability check

- The intent's unexplained archive-check pause maps to AC1–AC2 and the
  `sync.py`/`__init__.py` progress requirements.
- The requested explicit indicator maps to AC1, AC2, and AC6.
- The intent's archive-behavior and old-server constraints map to AC3, AC5,
  AC7, and the unchanged API/result requirements.
- The intent's audio exclusion maps to AC4 and the explicit no-audio-change
  requirement.
- The intent's testing and real-Anki constraints map to AC7 and the test and
  `tools/anki-addon-check/sync_check.py` requirements.
- Both intent open questions are carried into Open technical questions;
  the dialog auto-close concern is added from code inspection and is flagged,
  not silently resolved.
