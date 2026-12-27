# Spec: Notes-first Anki sync with on-demand audio (add-on side)

From: `intent.md` (2026-12-27) · Status: approved

## Acceptance criteria

- AC1 — **Given** a configured add-on and a server glossary of N words, **When**
  the user starts a sync against a server that supports text-only pulls,
  **Then** all N notes exist in the dated deck (model "LL Language Stories",
  `lls_<id>` tags, content guids) before any audio request is made — the
  note-writing phase performs zero TTS calls server-side.
- AC2 — **Given** the note phase completed, **When** the audio phase runs,
  **Then** audio is requested only for notes that need it (notes new to Anki;
  all notes when "Regenerate all audio" is ticked). Without regenerate, existing
  notes keep their Audio field and media file untouched; their text fields
  still update.
- AC3 — **Given** an interruption (network drop, Anki quit) at any point,
  **When** the user re-runs the sync, **Then** every note written so far is
  still present, no duplicates are created (guid + `lls_<id>` tag dedup), and
  audio is fetched only for notes still missing it. Nothing is ever deleted.
- AC4 — **Given** a re-sync with no glossary changes and no regenerate,
  **When** the sync runs, **Then** the server performs zero TTS synthesis and
  records zero TTS billed chars for this sync.
- AC5 — **Given** N total words across glossary + sets, **When** the sync runs,
  **Then** the progress dialog is determinate 0..N from the start, advances
  from 0 per entry (no jump straight to 50), and shows distinct phase labels
  ("Writing notes…", "Generating audio…").
- AC6 — **Given** "Overwrite speed of speech" ticked without "Regenerate all
  audio", **When** the sync runs, **Then** `?speed=` is sent on the text
  pull, audio is generated at that speed only for new notes, and no audio is
  generated server-side for already-present notes.
- AC7 — **Given** an old server without the text-only param, **When** the
  add-on syncs, **Then** it falls back to today's inline-`audioBase64` behavior
  (single-phase, audio inline) and the sync still works.
- AC8 — **Given** a glossary of several thousand words, **When** the sync
  runs, **Then** text pulls page at up to 200 entries, base64 audio is never
  held in memory during the note phase, notes are written with per-entry
  progress, and the sync completes without unbounded memory growth.
- AC9 — **Given** any completed sync, **When** the result dialog is shown,
  **Then** it reports the same counts as today (words/new/without audio/
  skipped), keeps the "nothing is ever deleted" footer, and notes that audio
  may still be generating when interrupted.

## Technical requirements

- Two-phase flow in `sync.py` `sync_all`: phase 1 loops all decks (global
  glossary, then each set from `pull_sets`) with a text-only pull
  (`pull`/`pull_all` gain an `audio=False` mode sending `?audio=0`) and
  `sync_collection` writes notes with an empty Audio field; phase 2 loops the
  same decks and fetches audio per entry that needs it, then `write_media` +
  Audio-field update. — `sync.py`
- Per-entry progress during download (not only per page): `pull_all` calls
  `on_progress` per entry as pages arrive. — `sync.py`
- Page size: `PULL_PAGE_LIMIT` raised 50 → 200 for text-only pulls (server
  `MAX_PAGE_LIMIT` is 200). — `sync.py`
- New audio fetch function (e.g. `pull_audio(server_url, token, entry_id,
  set_id, speed, force)` → base64) hitting the new server endpoint; entry ids
  validated with the existing `sanitize_entry_id`. — `sync.py`
- `ProgressTracker` extended so the grand total covers both phases and the
  bar stays determinate 0–100%. — `sync.py`
- Phase labels and dialog wiring for the two phases; determinate bar from the
  counts already fetched via `pull_count`/`pull_sets`. — `__init__.py`
- Dialog semantics unchanged: `overwrite` → `?speed=`, `regenerate` →
  `?force=1` + replace existing audio. — `__init__.py`, `dialog.py`
- Fallback: server rejects/lacks `?audio=0` (404/400 or entries still carry
  `audioBase64`) → old single-phase behavior. — `sync.py`
- Tests: fake server with text-only + audio endpoints; cover two-phase order,
  fallback, idempotent re-sync, interruption resume, speed-without-regenerate,
  invalid ids, per-entry progress. — `tests/test_sync.py`
- Real-Anki regression check extended for the two-phase flow. —
  `tools/anki-addon-check/`

## API changes

- Server (detailed in the llm-language-stories companion spec):
  - `GET /api/anki-sync/glossary?…&audio=0` → same payload, entries without
    `audioBase64` (field absent or null); no TTS performed.
  - New token-authed `GET /api/anki-sync/audio?id=<entryId>[&set=][&speed=][&force=1]`
    → `{ id, audioBase64 }` (shape finalized server-side; add-on accepts
    base64 JSON or raw mp3 with a content-type switch).
- Anki APIs (unchanged set): `mw.col` (`decks.id`, `find_notes`, `get_note`,
  `new_note`, `add_note`, `update_note`, `models.*`, `set_deck`,
  `remove_cards` for one_way), `col.media` (`write_data`, `trash_files`,
  `have`), `mw.taskman.run_in_background` / `run_on_main`, `QProgressDialog`.

## Config changes

- None. No new `config.json` key; `serverUrl`/`token`/`devMode` stay as-is;
  `dialog.py` exposes no new controls.

## Anki specifics

- Minimum Anki version unchanged (`manifest.json` `min_point_version: 50`).
- Threading unchanged: one background task (`run_in_background`,
  `uses_collection=True`); all UI updates marshalled via
  `taskman.run_on_main`; determinate `QProgressDialog` with no cancel button
  (cancel stays out of scope).

## Build and packaging impact

- None: `build.sh` unchanged, no new files in the package,
  `manifest.json` `human_version` NOT bumped (release-only, per repo rules).
  CI (`.github/workflows/ci.yml`) runs `pytest tests` + `build.sh` as before.

## Security considerations

- Bearer token stays in the `Authorization` header only; never logged, never
  in error messages or files (unchanged).
- HTTPS enforced by `validate_server_url` on every request (unchanged).
- Server-provided entry ids validated with `_ENTRY_ID_RE` before use in media
  filenames / `[sound:]` tags / searches (unchanged); audio endpoint responses
  get the same validation.
- Field HTML-escaping and `[sound:` defusing unchanged; only the Audio field
  carries a live `[sound:lls_<id>.mp3]` tag built from a validated id.

## Edge cases

- Old server without `?audio=0` → fallback to inline audio (AC7).
- Entry with empty sentence → no audio request; counted as "without audio".
- Per-entry TTS failure → note keeps text, audio skipped and counted, sync
  continues (as today).
- Network crash mid-audio-phase → all notes already written stay; re-sync
  fetches only missing audio (AC3).
- Old server without `count_only` → indeterminate-bar fallback preserved.
- Audio disabled in app settings (server `withAudio=false`) → audio endpoint
  returns null/404 per entry; sync completes notes-only with a clear label.
- Same word in glossary and a set → distinct guids (`lls-set:<id>` scope),
  unchanged.

## Flagged concerns

- Dual server behavior (inline `audioBase64` for old add-ons vs text-only for
  new) must be maintained until the 426 version gate has cycled all add-ons;
  keeping both paths forever is a maintenance cost. Proposed resolution:
  keep both (additive param), revisit after the gate turnover. Flagged, not
  silently dropped.
- Memory: phase 1 still accumulates one deck's entries in memory at a time,
  but text-only (no base64) — small. Streaming per page instead of per deck is
  possible but changes `sync_all`'s structure; deferred to plan stage.

## Open technical questions

1. Audio endpoint shape (per-entry GET vs batched POST) and response format —
   decided in the server-side spec; the add-on adapts.
2. Exact progress mapping across the two phases (audio-phase total is known
   only after the note phase's dedup — per-deck counts are available then).
3. Whether text-only pulls should skip or keep the server's per-page flat fee
   (server-side question).
4. Whether page size 50 → 200 is acceptable for `count_only`-less old
   servers in fallback mode (fallback keeps 50).
