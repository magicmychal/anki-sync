# Spec: Archive-check progress during Anki sync

From: `intent.md` (2026-12-31) · Status: draft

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
- AC4 — **Given** the archive check has finished, **When** the audio phase
  starts, **Then** the existing audio phase behavior, labels, counts, and
  result shape remain unchanged in this change; adding counter-based progress
  to audio is a separate scope decision.
- AC5 — **Given** archived words, restored notes, or tombstones are present,
  **When** a sync runs, **Then** the existing suspend, unsuspend, and approved
  global-deletion behavior and unique archived-note count remain unchanged.
- AC6 — **Given** the archive phase reports progress, **When** its label is
  rendered by the add-on, **Then** the label is escaped, contains no bearer
  token or server error details, and is delivered through the existing
  main-thread progress path.
- AC7 — **Given** the archive endpoint returns multiple pages or an empty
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
- Preserve archive collection mutations and result fields; only progress
  reporting may change — `sync.py` (`apply_archive_signal()` and
  `unsuspend_restored()`).
- Render the count-based archive label through the existing progress dialog
  and main-thread callback, retaining HTML escaping and the existing
  `done`/`total` values — `__init__.py` (`update_dialog()` and the existing
  `QProgressDialog` path).
- Ensure the progress dialog remains available across the notes → archive →
  audio phase transition; any Qt auto-close behavior must be verified rather
  than assumed — `__init__.py`.
- Record the repo-wide counter-based sync progress convention — `AGENTS.md`.
- Add fake-opener/collection tests for count-based event ordering and values,
  the archive label, no indicator on 404 or empty payload, paged payloads, and
  preservation of existing archive results — `tests/test_sync.py` (the existing
  archive and progress test classes).
- Extend the local real-Anki regression check with archive-phase progress
  evidence where the harness can observe it; do not treat fake-collection
  tests as a manual GUI smoke test — `tools/anki-addon-check/sync_check.py`.
- No changes are required to `dialog.py`, `config.json`, `manifest.json`,
  `build.sh`, or `.github/workflows/ci.yml` for the archive-only implementation.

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
  result, and show no archive indicator.
- Empty archived payload: preserve the existing behavior and show no archive
  indicator because there is no countable archive work.
- Multi-page archived payload: preserve first-page `sets`/`tombstones` and
  accumulated `words` semantics while reporting retrieved/total counts.
- Archive request failure: retain the existing non-fatal failure recording and
  continue to audio; token errors must still propagate.
- Notes-phase 100% transition: the archive indicator must not be lost because
  the dialog automatically closes or resets.

## Flagged concerns

- The new `AGENTS.md` convention says all Anki sync actions should use
  counter-based progress, while this change's intent currently excludes the
  audio phase. The owner must decide whether audio and migration progress are
  part of this change or separate follow-ups.
- Qt's `QProgressDialog` defaults `autoReset` and `autoClose` to true. Reaching
  the maximum can reset and hide the dialog; this may explain the blank
  transition. Disabling both behaviors would keep the dialog open, but the
  actual GUI behavior still needs verification.

## Open technical questions

1. Does the repo-wide counter-based convention require this change to also
   update the audio and migration phases, or are those separate follow-ups?
2. Does the existing Qt progress dialog auto-close at the notes-phase 100%
   transition, and should both auto-reset and auto-close be disabled to keep
   the archive indicator visible?

## Resolved decisions

1. Archive progress is count-based (`done`/`total`), not indeterminate.
2. The archive indicator is shown only when archive data is returned; 404 and
   empty-payload cases do not show it.

## Traceability check

- The intent's unexplained archive-check pause maps to AC1–AC2 and the
  `sync.py`/`__init__.py` progress requirements.
- The requested count-based indicator maps to AC1, AC2, AC6, and AC7.
- The intent's 404 decision maps to AC3 and the no-indicator edge cases.
- The intent's archive-behavior constraints map to AC5 and the unchanged
  API/result requirements.
- The intent's audio exclusion maps to AC4, with the repo-wide convention
  explicitly flagged for a scope decision.
- The intent's testing and real-Anki constraints map to AC7 and the test and
  `tools/anki-addon-check/sync_check.py` requirements.
- The new `AGENTS.md` rule is recorded in Technical requirements and its
  broader scope is flagged rather than silently implemented.
