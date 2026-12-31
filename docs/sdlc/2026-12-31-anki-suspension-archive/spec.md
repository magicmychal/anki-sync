# Spec: Propagate manual Anki suspension to the app archive

From: `intent.md` (2026-12-31) · Status: approved

## Acceptance criteria

Each criterion is independently checkable; validate-change walks this list
with Pass/Fail and evidence.

- AC1 — **Given** a synced global-glossary note is active in the app and the
  user manually suspends at least one of its cards in Anki, **When** the next
  sync runs, **Then** the add-on requests archival of that entry and the app's
  active glossary no longer contains it. The Anki note remains in the
  collection.
- AC2 — **Given** a synced personal-set note is active in the app and the user
  manually suspends at least one of its cards, **When** the next sync runs,
  **Then** the corresponding set word is archived in the app, using the
  correct set and entry identity.
- AC3 — **Given** a note has multiple cards and only some are suspended, **When**
  sync evaluates the note, **Then** the suspension archives the app entry;
  no restore is sent while any card remains suspended.
- AC4 — **Given** the user manually unsuspends cards until all cards of a
  synced note are unsuspended, **When** the next sync runs, **Then** the
  add-on requests restoration of the corresponding global or set entry and
  the app entry becomes active again.
- AC5 — **Given** an entry is already archived in the app and the user
  manually unsuspends all of its Anki cards, **When** the next sync runs,
  **Then** the app entry is restored and the cards remain unsuspended; a stale
  archived payload does not immediately archive/re-suspend it again.
- AC6 — **Given** no manual card-state change occurred, **When** a sync runs,
  **Then** the existing app-to-Anki archive/restore behavior is preserved and
  add-on-driven suspension does not create a reverse-sync loop or unnecessary
  archive/restore requests.
- AC7 — **Given** global and personal-set notes are present in one collection,
  **When** reverse signals are produced, **Then** each signal targets the
  correct global or set entry and no entry is archived/restored in the wrong
  scope.
- AC8 — **Given** the server does not provide the new reverse operation (for
  example, it returns 404), **When** sync runs, **Then** the existing notes,
  audio, migration, and app-to-Anki archive flows continue; the unavailable
  reverse operation is reported without exposing the bearer token.
- AC9 — **Given** a note uses a legacy `lls_<id>` tag, **When** reverse
  processing runs, **Then** it is resolved through the existing legacy
  compatibility path; invalid entry ids or missing notes are skipped safely
  and other notes continue to sync.
- AC10 — **Given** reverse archive/restore work is performed, **When** sync
  reports progress or results, **Then** countable work uses counter-based
  `done`/`total` progress and failures are visible; no unexplained
  indeterminate pause is introduced.
- AC11 — **Given** any sync includes reverse processing, **When** it completes,
  **Then** note creation, field updates, audio writing, deck placement, guid
  deduplication, migration, and the existing approved deletion exception are
  preserved; this change deletes no Anki notes or cards.
- AC12 — **Given** a reverse request is sent, **When** authentication or server
  validation fails, **Then** no token is logged or included in an error and
  the failure follows the existing sync error/fallback behavior.
- AC13 — **Given** the same manual state is synced repeatedly, **When** sync
  runs again, **Then** repeated signals are safe and do not create duplicate
  app entries or flip the app state without a new manual change.
- AC14 — **Given** a real Anki collection with a synced note, **When** a user
  manually suspends and later unsuspends its cards and syncs, **Then** the
  corresponding app state follows AC1–AC5 using public Anki APIs.

## Technical requirements

Mapped to exact existing files. Exact reverse-API and state-transition design
points that cannot be determined yet are listed under Open technical
questions rather than guessed here.

- Add public-Anki card/note inspection needed to determine suspension state,
  and integrate it with the existing sync/archive flow — `sync.py`
  (`sync_all()`, `apply_archive_signal()`, `unsuspend_restored()`, and the
  existing card helpers).
- Track manual Anki archive/restore transitions with a note tag, keeping its
  lifecycle distinct from the existing `ga_arch_suspended` marker; research
  will define the exact tag schema and transition rules — `sync.py`,
  `tests/test_sync.py`.
- Map personal-set reverse signals using the set-named deck and the set
  identity already available during sync; research must handle renamed decks
  and legacy notes without changing note-shape parity — `sync.py`.
- Add the add-on HTTP operation(s) for app archive/restore signals, using the
  existing bearer-token header, HTTPS URL validation, entry-id validation,
  and established HTTP error mapping — `sync.py` (the HTTP client section).
- Preserve existing archive result fields and add count-based progress and
  failure reporting for reverse work without changing existing archive
  mutation semantics except for the approved manual-restore case — `sync.py`
  (`result_message()`, `sync_all()`).
- Extend the fake collection and HTTP opener tests for suspension state,
  global/set signals, manual versus add-on transitions, paging/batching if
  required, errors, and regression coverage — `tests/test_sync.py`.
- Add a real-Anki regression case for manually suspending and unsuspending a
  synced note and verifying the reverse sync behavior —
  `tools/anki-addon-check/sync_check.py`.
- If a new sync phase needs UI progress, use the existing background-task and
  main-thread progress path; do not add a new options dialog — `__init__.py`.
- No new config key, dialog setting, package dependency, packaging change, or
  version bump is required — `dialog.py`, `config.json`, `manifest.json`,
  `build.sh`, `.github/workflows/ci.yml`.

## API changes

- Server endpoints: new or extended bearer-token-authenticated Anki sync
  operation(s) for archiving and restoring global and personal-set entries.
  The exact method, path, request body, response body, batching, and
  partial-error contract are open technical questions; the existing browser
  session-authenticated archive routes must not be repurposed implicitly.
- Existing `GET /api/anki-sync/archived` remains compatible with released
  add-ons; any change needed to prevent stale archive signals from
  overriding a manual restore must preserve its existing response shape and
  paging behavior.
- Anki APIs: public note/card inspection and the existing public scheduler
  suspend/unsuspend APIs. The exact public property or method for reading
  suspension state on Anki 2.1.50+ must be confirmed in research; no private
  backend modules are allowed.

## Config changes

- None. Existing `serverUrl`, `token`, and `devMode` configuration is reused;
  `dialog.py` gains no setting.

## Anki specifics

- Minimum Anki version remains 2.1.50 (`manifest.json` `min_point_version: 50`).
- Reverse processing stays in the existing background sync task with
  collection access serialized by `mw.taskman`; progress remains marshalled
  through the existing main-thread callback in `__init__.py`.
- No direct SQLite access, AnkiConnect, helper app, or private Anki modules.

## Build and packaging impact

- `build.sh` and the `.ankiaddon` file list are unchanged; tests and tools
  remain excluded.
- `manifest.json` `human_version` is not bumped without an explicit release
  request.
- No new package files or dependencies are expected.

## Security considerations

- Reuse the existing bearer token only in the `Authorization` header; never
  log it or include it in progress labels, errors, or committed files.
- Preserve HTTPS enforcement and existing token error mapping.
- Validate every entry id before using it in Anki searches or server requests;
  skip invalid ids without aborting unrelated sync work.
- The server must authenticate the token and enforce per-user ownership for
  every global/set archive or restore operation.

## Edge cases

- A note with no cards, a partially suspended multi-card note, and a note with
  all cards unsuspended must be distinguished correctly.
- Legacy `lls_<id>` notes and notes missing from the collection must not cause
  crashes or incorrect cross-entry operations.
- Add-on-driven suspension must not be mistaken for a new manual archive
  request; a genuine manual unsuspension of an archived entry must be
  distinguishable from the add-on's own restore operation.
- Old servers without the reverse endpoint, invalid tokens, foreign entry
  ids, malformed responses, and partial request failures must not destroy
  existing sync progress or expose secrets.
- A manual restore must win over a stale archived response for that entry,
  while an unchanged archived entry retains the existing app-to-Anki behavior.

## Flagged concerns

- The previous archive spec's AC9 says a still-archived app entry wins and
  manually unsuspended cards are suspended again. The approved intent
  explicitly requires manual unsuspension to restore an already-archived
  entry. The implementation must resolve this as an explicit manual-action
  override and update the old regression expectation; it cannot satisfy both
  behaviors for the same event.
- The current `sync_all()` order is notes → `apply_archive_signal()` →
  `unsuspend_restored()` → audio. If a user manually unsuspends an archived
  note, `apply_archive_signal()` can suspend it again before reverse restore
  logic runs. Research must define ordering and tag handling so a manual
  restore wins over the stale archived payload.
- Existing entry tags do not explicitly identify global versus set scope.
  Set decks are named from sanitized set names, but names are user-renameable
  and the sync already has set ids; research must choose a safe mapping without
  breaking note-shape parity or legacy notes.

## Open technical questions

1. Research and choose the best public Anki 2.1.50+ API/property for reading
   card suspension state, and make the fake collection model it faithfully.
2. Define the exact manual-transition tag schema and lifecycle, including
   initial sync, partial multi-card states, and interaction with the existing
   `ga_arch_suspended` tag.
3. Confirm the set-name/deck mapping (`genau.academy::<Language>::<sanitized
   set name>`) and define safe handling for renamed decks, legacy notes, and
   cases where the existing `set_id` is available.
4. Define the bearer-token API contract for reverse archive/restore
   operations. The existing browser routes use session authentication, so a
   new token-authenticated write path is required; research must settle its
   path, body, response, batching, and partial-failure behavior.
5. Research reverse processing order with `apply_archive_signal()` and
   `unsuspend_restored()` so a manual restore is not overwritten by a stale
   archived payload.
