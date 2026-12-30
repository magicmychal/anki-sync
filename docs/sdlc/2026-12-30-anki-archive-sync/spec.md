# Spec: Add-on consumption of server archive/restore signals

From: `intent.md` (2026-12-30, approved) · Status: draft

## Acceptance criteria

Each criterion is independently checkable; validate-change walks this list
with Pass/Fail and evidence.

- AC1 — **Given** a global glossary word is archived on the server and its
  note exists in Anki (tagged `ga_<id>`), **When** the add-on syncs, **Then**
  the note's cards are suspended (leave review rotation) and the note
  remains in the collection.
- AC2 — **Given** a set word is archived on the server, **When** the add-on
  syncs, **Then** the matching Anki cards (found by `ga_<id>` tag) are
  suspended, for both global and per-set sync flows.
- AC3 — **Given** a whole personal set is archived on the server (the
  response `sets` array and/or `words` array carry its entries), **When**
  the add-on syncs, **Then** all cards for that set's words are suspended.
- AC4 — **Given** a note was suspended by a previous sync (carrying the
  add-on's archive-suspension tracking tag) and its entry is no longer in
  the archived list (restored on the server), **When** the add-on syncs,
  **Then** its cards are unsuspended and the tracking tag is removed.
- AC5 — **Given** the global glossary was cleared on the server
  (tombstones with `scope: "global"` present in the response), **When**
  the add-on syncs, **Then** the corresponding Anki notes are deleted —
  the single owner-approved exception to the never-delete invariant.
- AC6 — **Given** a tombstone with `scope: "set:<setId>"` is present,
  **When** the add-on syncs, **Then** the matching notes are suspended
  (NOT deleted — deletion is only approved for global clear-all).
- AC7 — **Given** the server does not implement `GET /api/anki-sync/archived`
  (HTTP 404), **When** the add-on syncs, **Then** the archive phase is
  skipped silently and all existing sync behavior is unchanged.
- AC8 — **Given** the archived endpoint returns an entry id that fails
  `sanitize_entry_id()` validation, **When** the add-on processes the
  signal, **Then** that entry is skipped and the sync continues with the
  remaining entries (existing F-1/F-2 hardening).
- AC9 — **Given** a note's cards are suspended by the sync and the user
  manually unsuspends them in Anki, **When** the next sync runs and the
  entry is still archived, **Then** the cards are suspended again (the
  add-on enforces archive state, overriding manual unsuspension).
- AC10 — **Given** a word is re-added on the server (the server restores
  the archived row by `normalized_key`, preserving archived edits), **When**
  the add-on syncs, **Then** the entry disappears from the archived list,
  the note's cards are unsuspended, and field updates propagate on the
  next pull (the entry is active again).
- AC11 — **Given** any sync run that includes the archive phase, **When**
  the sync completes, **Then** all pre-existing behavior is preserved:
  note creation, field updates, audio writing, deck placement, guid dedup,
  notetype migration, and the two-phase notes→audio flow.
- AC12 — **Given** the archive phase suspended, unsuspended, or deleted
  any notes/cards, **When** the sync result dialog is shown, **Then** the
  counts of suspended / unsuspended / deleted items are visible to the user.
- AC13 — **Given** the archived endpoint returns a large list requiring
  paging (`?offset=&limit=`), **When** the add-on processes it, **Then**
  all pages are fetched and every archived entry is handled.
- AC14 — **Given** a tombstone references an entry id whose note does not
  exist in the collection (already deleted manually), **When** the add-on
  processes the tombstone, **Then** it is skipped silently (counted as
  skipped, not an error).

## Technical requirements

Mapped to exact existing files. Format: requirement → file(s).

### HTTP client — new archived-endpoint pull

- **`pull_archived(server_url, token, timeout=120, opener=None, addon_version=None, set_id=None, offset=None, limit=None, since=None)`** — `sync.py`.
  GET `{serverUrl}/api/anki-sync/archived` with the bearer token and
  `X-GA-Addon-Version` header (same pattern as `pull_sets`). Supports
  `?set=<id>`, `?offset=`, `?limit=`, `?since=` query params. Returns the
  parsed payload `{sets, words, tombstones, total}`. Returns `None` on
  HTTP 404 (server without the endpoint — caller skips the archive phase).
  401 maps to `TokenInvalidError`/`TokenExpiredError` like `pull_sets`.
  All entry ids in the response are validated with `sanitize_entry_id()`
  before use.

### Archive signal processing — collection operations

- **`apply_archive_signal(col, archived_payload)`** — `sync.py`.
  Processes the parsed archived payload against the collection:
  - For each entry in `words`: find notes by `tag:ga_<id>` (and legacy
    `tag:lls_<id>`), suspend their cards, add the tracking tag
    `ga_arch_suspended` to the note.
  - For each entry in `sets`: the server cascades set archival to words,
    so the `words` array already carries those word ids — no separate
    set-level handling needed. (The `sets` array is informational.)
  - For each entry in `tombstones` with `scope == "global"`: find notes
    by `tag:ga_<entryId>` and **delete** the notes (exception to
    never-delete). For `scope == "set:<setId>"`: suspend only, do not
    delete.
  - Returns `{"suspended": n, "unsuspended": n, "deleted": n, "skipped": n}`.
- **`unsuspend_restored(col, archived_payload)`** — `sync.py`.
  Find all notes carrying the tracking tag `ga_arch_suspended`. For each,
  extract the entry id from its `ga_<id>` tag. If that id is NOT in the
  archived `words` list (and not in a global tombstone), unsuspend its
  cards and remove the tracking tag. Returns the unsuspended count.
- **`suspend_note_cards(col, note)`** / **`unsuspend_note_cards(col, note)`** —
  `sync.py`. Suspend/unsuspend all cards of a note using public Anki APIs
  (exact API to be confirmed by research — see open questions). Must work
  on both real collections and the fake collection in tests.
- **`delete_notes_by_tag(col, tag)`** — `sync.py`. Find notes by tag and
  delete them via the public Anki note-deletion API. Returns the count.
  Used ONLY for global tombstones.
- **Tracking tag constant** — `sync.py`: `ARCHIVE_SUSPEND_TAG = "ga_arch_suspended"`.

### Sync integration

- **`sync_all()`** — `sync.py`: after the notes phase (phase 1) and before
  or after the audio phase (phase 2) — ordering to be decided (open
  question #1) — call `pull_archived()` then `apply_archive_signal()` and
  `unsuspend_restored()`. Merge the counts into the result dict.
  On 404 from `pull_archived()`, skip the archive phase entirely.
- **Result dict** — `sync.py`: `sync_all()` returns
  `{"decks": [...], "failures": [...], "archive": {"suspended": n, "unsuspended": n, "deleted": n, "skipped": n}}`.
  The `archive` key is always present (all zeros when the endpoint 404s
  or no signals are found).
- **`result_message()`** — `sync.py`: when the `archive` counts are
  non-zero, add a line to the result dialog showing suspended /
  unsuspended / deleted counts. English-only, HTML-escaped.

### Test infrastructure

- **`tests/test_sync.py`** — extend `FakeCollection` with:
  - `suspend_cards(card_ids)` / `unsuspend_cards(card_ids)` — set/clear a
    `suspended` flag on `FakeCard`.
  - `remove_notes(note_ids)` — remove notes and their cards.
  - `FakeCard` gains a `suspended` attribute (default `False`).
  - New test class `ArchiveSignalTests` covering AC1–AC14.

### Local regression check

- **`tools/anki-addon-check/sync_check.py`** — optionally add checks for
  the archive signal against a real Anki collection (suspend/unsuspend/
  delete via public APIs). Local-only, not in CI.

### Files with NO changes

- `dialog.py` — sync options dialog unchanged.
- `config.json` — no new keys.
- `manifest.json` — `human_version` bump only on explicit user request.
- `build.sh` — no changes (same files packaged).
- `__init__.py` — no changes (result_message in sync.py handles display).

## API changes

- **Server endpoints called by the add-on**:
  - `GET /api/anki-sync/archived` — **new** (server-side, already approved
    in llm-language-stories). Request: bearer token + optional
    `?set=<id>`, `?offset=`, `?limit=`, `?since=`. Response:
    ```json
    {
      "sets": [{ "id": "...", "archivedAt": 1234567890 }],
      "words": [{ "id": "...", "setId": "..." | null, "archivedAt": 1234567890 }],
      "tombstones": [{ "entryId": "...", "scope": "global" | "set:<setId>", "deletedAt": 1234567890 }],
      "total": 42
    }
    ```
  - `GET /api/anki-sync/glossary` — **unchanged** (archived entries are
    filtered out server-side; the add-on does not receive them).
  - `GET /api/anki-sync/sets` — **unchanged** (archived sets excluded
    server-side).
- **Anki APIs used** (public, documented — exact names to be confirmed
  by research):
  - Card suspension: suspend/unsuspend card ids via the scheduler or
    collection API.
  - Note deletion: remove notes (and their cards) via the collection API.
  - Note search: `col.find_notes("tag:ga_<id>")` (already used).
  - Note retrieval: `col.get_note(nid)` (already used).

## Config changes

- **None.** No new `config.json` keys. The archived endpoint uses the
  existing `serverUrl` and `token` config values.

## Anki specifics

- **Minimum version**: Anki 2.1.50 (`min_point_version: 50` in
  `manifest.json` — unchanged).
- **Public APIs only**: no private/undocumented `anki` or `aqt` modules.
  Card suspension/unsuspension and note deletion must use documented
  public API surface. Candidate APIs (to be verified by research):
  `col.sched.suspend_cards(ids)` / `col.sched.unsuspend_cards(ids)`,
  `col.remove_notes(ids)`. The research stage must confirm which APIs are
  stable across Anki 2.1.50 through current releases.
- **Threading model**: the archive phase runs inside the existing
  `sync_all()` background task (`mw.taskman.run_in_background` with
  `uses_collection=True`), same as the notes and audio phases. Collection
  access is serialized by the task manager. No new threading.
- **Progress dialog**: the archive phase is quick (one HTTP call + local
  collection operations). It can reuse the existing progress dialog or
  run without additional progress indication. To be decided in planning.

## Build and packaging impact

- `build.sh` — **no changes**. Same files packaged
  (`__init__.py`, `sync.py`, `dialog.py`, `config.json`, `manifest.json`,
  `README.md`).
- `manifest.json` — `human_version` bump **only when the user explicitly
  requests a release** (per repo rules). Not part of this change.
- No new files added to the package. All changes are within `sync.py`
  and `tests/test_sync.py` (tests are excluded from the package).

## Security considerations

- **Bearer token**: sent only in the `Authorization` header, never logged,
  never in error messages. Same pattern as all existing endpoints.
- **HTTPS only**: `validate_server_url()` enforcement unchanged. No SSL
  verification bypass.
- **Entry ID sanitization**: every id from the archived endpoint
  (`words[].id`, `sets[].id`, `tombstones[].entryId`) is validated with
  `sanitize_entry_id()` before use in Anki search queries
  (`tag:ga_<id>`) or any other collection operation. Invalid ids are
  skipped (AC8).
- **Response validation**: the archived payload is parsed defensively —
  missing keys default to empty lists, non-dict entries are skipped.
- **No secrets in committed files**: unchanged.
- **Deletion scope**: note deletion is restricted to tombstones with
  `scope == "global"` only. Set-scope tombstones lead to suspension,
  never deletion (AC6). This prevents accidental data loss.

## Edge cases

- **Old server (404)**: `pull_archived()` returns `None`; the archive
  phase is skipped; sync behaves exactly as before (AC7).
- **Invalid entry id in response**: skipped via `sanitize_entry_id()`,
  counted in `skipped`, sync continues (AC8).
- **Tombstone for a non-existent note**: skipped silently, counted as
  skipped (AC14).
- **Set-scope tombstone**: notes are suspended, NOT deleted (AC6).
- **User manually unsuspends an archived card**: next sync re-suspends it
  (AC9) — the add-on enforces archive state.
- **User manually deletes a suspended note**: next sync finds no note for
  that tag; nothing happens (no error).
- **Entry archived then restored between syncs**: the entry never appears
  in the archived list; if it was never suspended, nothing happens. If it
  was suspended and the tracking tag is present, it is unsuspended (AC4).
- **Large archived list**: paging via `?offset=&limit=` (AC13). The
  add-on fetches all pages.
- **Legacy `lls_<id>` tags**: notes with old tags are found and migrated
  (existing migration logic handles this); the archive signal works with
  both `ga_<id>` and `lls_<id>` tags.
- **Note with multiple cards**: all cards of the note are suspended/
  unsuspended together.
- **`.apkg`-imported note with same guid but no `ga_` tag**: NOT touched
  by the archive signal (the add-on only operates on notes it owns,
  found by `ga_<id>` tag).

## Flagged concerns

- **"Archived notes stay in sync" vs. server filtering**: The intent
  states "archived notes continue to receive field updates on re-sync
  (text, translation, sentence) even while their cards are suspended."
  However, the server's `GET /api/anki-sync/glossary` filters archived
  entries out (`archived_at IS NULL`), so the add-on never receives
  archived entries in the pull payload and cannot update their fields.
  Field updates for an entry only propagate after it is restored (active
  again). The spec's AC10 reflects this: updates propagate after restore.
  The intent's wording should be clarified — either the server must
  include archived entries in the pull (a server change), or the
  requirement is simply "notes are not deleted while suspended."
- **No "restored" signal from server**: The archived endpoint response
  contains only currently-archived entries and tombstones — no list of
  recently-restored entries. The add-on must track suspension state
  locally (via the `ga_arch_suspended` tracking tag) to know which notes
  to unsuspend. This is a client-side state machine; if the add-on's
  local state is lost (e.g., tag manually removed), restored entries
  will not be unsuspended automatically.
- **Set-level archive redundancy**: The server response includes both
  `sets` (set ids) and `words` (word ids with `setId`). Since set
  archival cascades to words server-side, the `words` array already
  contains all affected word ids. The `sets` array is redundant for
  the add-on's purposes. The spec treats `sets` as informational only.

## Open technical questions

1. **Exact public Anki APIs for suspend/unsuspend/delete across 2.1.50+**:
   `col.sched.suspend_cards()` vs `col.backend.suspend_cards()` vs other
   variants. Which APIs are stable and documented across the full
   supported version range? → feeds research-options.
2. **Sync ordering**: should the archive phase run before the notes
   phase (suspend first, then pull active entries), after the notes
   phase but before audio, or after everything? Does it matter since
   archived entries are filtered from the pull anyway?
3. **Result count display**: exact format and placement of suspended /
   unsuspended / deleted counts in `result_message()`. Separate section,
   extra lines, or integrated into existing deck lines?
4. **Tracking tag design**: the name `ga_arch_suspended` and whether it
   should encode the entry id (e.g., `ga_arch_suspended_<id>`) for easier
   lookup, or be a plain marker tag.
5. **Paging strategy for the archived endpoint**: does the add-on fetch
   all pages eagerly, or use `?since=` for delta sync? The server
   supports both `?offset=&limit=` and `?since=`.
6. **Set tombstone handling**: the server spec only mandates deletion
   for global clear-all. Should set-scope tombstones ever lead to
   deletion, or is suspension always sufficient? (Spec defaults to
   suspension-only for set scope.)
