# Plan: Notes-first Anki sync with on-demand audio (add-on side)

Goal: the add-on writes every note first (text-only pull, no TTS) and only then
fetches audio for the notes that need it, so a sync is fast, interruption-safe
and a re-sync costs zero TTS.

From: `spec.md` (2026-12-27) · Status: approved

Spec: `docs/sdlc/2026-12-27-notes-first-audio/spec.md` (Status: approved).
Companion (server, ships first — DONE at `582663cc` in llm-language-stories):
`docs/sdlc/2026-12-27-notes-first-audio/spec.md` there.

Global constraints (copied from the spec):

- **No new dependencies** — Python stdlib only (`urllib`, `json`, `base64`),
  PyQt for the dialog. Nothing to install; Anki's bundled Python only.
- **No config change**: `config.json` keys (`serverUrl`, `token`, `devMode`)
  stay as-is; `dialog.py` gains no control. `manifest.json`
  `human_version` is NOT bumped (release-only, explicit request).
- **Bearer token stays in the `Authorization` header only** — never logged,
  never in a message, never in a file. Every request goes through
  `validate_server_url` (HTTPS except the dev localhost allowance).
- **Server ids validated** with `sanitize_entry_id` before they reach a media
  filename, a `[sound:]` tag or a search.
- **Field text is HTML-escaped / `[sound:` defused** (`escape_field`); only the
  Audio field carries a live `[sound:lls_<id>.mp3]` tag.
- **Nothing is ever deleted from Anki.** Public Anki APIs only (`mw.col`,
  `col.media`, `col.models`, `mw.taskman`); Anki 2.1.50+ (`min_point_version:
  50` unchanged).
- Note-shape parity with the app's `.apkg` export is untouchable: model "LL
  Language Stories", five fields, `lls_<id>` tags, content guids, dated deck.
- Server contract (already shipped, do not change): `?audio=0` on the pull;
  `POST /api/anki-sync/audio` with `{ ids: [1..200], set?, speed?, force? }` →
  `{ entries: [{ id, audioBase64: string | null }] }` in request order, same
  426 gate, ids only (no text from the add-on).

Branch: `feature/notes-first-audio-sync` — every task commits here.

## Task 1 — Text-only pull: `audio` mode, 200-entry pages, per-entry progress

- **Files**: Modify `sync.py` (`PULL_PAGE_LIMIT` :357, `pull` :365, `pull_all`
  :472). Modify `tests/test_sync.py` (`PullTests`, the `pull_all` tests
  around :700–790).
- **What changes**:
  - `TEXT_PULL_PAGE_LIMIT = 200` next to `PULL_PAGE_LIMIT = 50` (kept: the
    inline/fallback mode still pages at 50, the server's cap is 200).
  - `pull(..., audio=True)`: when `audio` is false, append `audio=0` to the
    query string (last param, after `force`), before the URL is built. Default
    `True` → today's URL is byte-identical.
  - `pull_all(..., audio=True, limit=None)`: resolve `page_limit = limit if
    limit is not None else (PULL_PAGE_LIMIT if audio else TEXT_PULL_PAGE_LIMIT)`
    and forward `audio=audio` to every `pull`. Keep the explicit-`limit`
    behavior (tests pass `limit=2`).
  - Per-entry progress: after a page arrives, call `on_progress(offset + i + 1,
    total)` for each entry of that page (`total` = the response's `total`, or
    `None` when the server has no paging). An empty page still emits
    `on_progress(len(entries), total)` once, so an empty glossary reports
    `(0, 0)`. The final call therefore always reports the full total.
- **Verify** (RED→GREEN): new tests in `PullTests` first —
  `pull(..., audio=False)` requests a URL ending in `audio=0` and without it
  the URL is unchanged; `pull_all(audio=False)` sends `limit=200` (assert the
  `limit=200` query) and `pull_all()` keeps `limit=50`; per-entry progress for
  a 5-entry/limit-2 paged server is `[(1,5),(2,5),(3,5),(4,5),(5,5)]`; empty
  glossary still `[(0,0)]`. Update the three existing `pull_all` progress
  assertions (:729, :747, :759) to the per-entry sequence. Then
  `python3 -m pytest tests -v`. Commit.

## Task 2 — Note writer split: `sync_notes` (phase 1) and `sync_audio` (phase 2)

- **Files**: Modify `sync.py` (`sync_collection` :710 → add two functions
  next to it: `sync_notes`, `sync_audio`; `write_media` :635 is reused
  unchanged). Modify `tests/test_sync.py` (`SyncCoreTests`).
- **What changes** — `sync_collection` keeps its signature and behavior
  byte-identically (it is the inline/fallback path and the old-server path);
  two new public functions do the two-phase work, sharing its dedup logic:
  - `sync_notes(col, payload, on_progress=None, set_id=None,
    regenerate_audio=True)` → `{"result": {...}, "need_audio": [entry_id]}`.
    Writes **text only**: same guid (`note_guid`), same `lls_<id>` tag, same
    `ensure_model`/`deck.id`/`cards_mode`/`move_cards_to_deck`/`drop_cards_except`
    handling as `sync_collection`, with the same result keys (`deck`, `total`,
    `added`, `updated`, `already_present`, `skipped_audio`, `skipped_invalid`).
    Differences: fields come from `note_fields(entry, None)` (so a new note's
    Audio field is `""`); an existing note's **Audio field is never touched**
    (only the four text fields are assigned); `skipped_audio` stays 0 here
    (audio has not been attempted yet). `need_audio` collects, in payload
    order, the entry ids that still need audio: `regenerate_audio` is true, or
    the note's `lls_<id>.mp3` is not in `col.media`
    (`col.media.have(filename)`), or its Audio field is empty. Entries with no
    sample sentence, and entries whose note is another sync's
    (`already_present`), are never added.
  - `sync_audio(col, payload, audio_map, need_audio, on_progress=None)` →
    `{"written": n, "skipped": n}`. For each id in `need_audio`: `b64 =
    audio_map.get(id)`; when falsy → `skipped += 1` and continue (per-entry TTS
    failure / audio disabled server-side); else `write_media` `lls_<id>.mp3`
    and set the Audio field of the note found by `tag:lls_<id>` to
    `[sound:lls_<id>.mp3]`, `col.update_note(note)`. Ids re-validated with
    `sanitize_entry_id`; a note that cannot be found is skipped, never created.
    `on_progress(done, total)` per id.
- **Verify** (RED→GREEN): tests first — `sync_notes` on an empty collection
  adds notes whose Audio field is empty and whose four text fields match
  `sync_collection`'s output for the same payload; a second `sync_notes` on the
  same payload updates in place and returns `need_audio` only for entries whose
  media is missing (after `sync_audio` fills them, a following `sync_notes`
  returns `need_audio == []` unless `regenerate_audio=True`); an existing
  note's Audio field survives `sync_notes`; a note with no sentence never
  lands in `need_audio`; `sync_audio` writes media + field, counts a missing
  `b64` as skipped, ignores an invalid id, and does not create notes for ids
  that are gone. Then `python3 -m pytest tests -v`. Commit.

## Task 3 — `pull_audio`: the batched audio request

- **Files**: Modify `sync.py` (new function after `fetch_preview` :509).
  Modify `tests/test_sync.py` (new `PullAudioTests` class next to
  `PullTests`).
- **What changes**:
  - `AUDIO_BATCH = 200` (the server's cap).
  - `pull_audio(server_url, token, ids, timeout=120, opener=None,
    addon_version=None, set_id=None, speed=None, force=False)` →
    `dict[str, str] | None`.
    URL `{serverUrl}/api/anki-sync/audio`; `urllib.request.Request` with
    `method="POST"`, headers `Authorization: Bearer <token>`,
    `Content-Type: application/json` and `X-LLS-Addon-Version` when
    `addon_version` is set; body `json.dumps({"ids": [...], "set": ...,
    "speed": ..., "force": ...})` with `set`/`speed`/`force` present only when
    given (`speed` formatted `"%g"`). Ids are filtered through
    `sanitize_entry_id` first (an invalid id never reaches the server); more
    than `AUDIO_BATCH` ids is a programming error — raise `SyncError`.
    Returns `{id: base64}` for every response entry with a truthy
    `audioBase64` (nulls omitted). `HTTP 404` → `None` (a server without the
    endpoint); `401` → `_raise_for_401` (TokenInvalid/TokenExpired); `426` →
    `AddonOutdatedError` through `_http_sync_error`; `URLError` →
    `SyncError("Could not reach the server: …")`.
- **Verify** (RED→GREEN): tests first — a fake opener records method, headers
  and body: POST, JSON content type, bearer header, `ids` in request order,
  `set`/`speed`/`force` only when passed, `speed` as `1.2` not `1.200000`;
  response with one null and one audio → map holds only the audio; invalid ids
  dropped from the body; 404 → `None`; 401 → `TokenInvalidError`; 426 →
  `AddonOutdatedError`; a connection error → `SyncError`. Then
  `python3 -m pytest tests -v`. Commit.

## Task 4 — `sync_all`: two phases with an interrupted-safe resume

- **Files**: Modify `sync.py` (`sync_all` :887, `_pull_set_once` :871; leave
  `ProgressTracker` :806 exported and untouched — see non-choices). Modify
  `tests/test_sync.py` (`SyncAllTests`, plus the `_router` fakes with an
  `/api/anki-sync/audio` route).
- **What changes** — `sync_all(..., deck_totals=None)`:
  - **Counts** (progress only, never fatal): when `deck_totals` is None,
    `pull_count` for the glossary and `s["wordCount"]` per set; a failing
    count is ignored and the phase total grows as decks complete.
  - **Phase 1 (notes)**: for the glossary and then every set in `pull_sets`
    order, `pull_all(audio=False, ...)`. When the payload's entries still
    carry a truthy `audioBase64` (a pre-`audio=0` server ignored the param),
    write it with `sync_collection` exactly as today (inline mode, no audio
    phase for that deck). Otherwise `sync_notes(...)` and remember
    `(payload, need_audio, set_id)` for phase 2. Per-deck errors keep the
    current retry-once-then-`failures` behavior, and `TokenInvalidError` /
    `TokenExpiredError` still propagate.
  - **Phase 2 (audio)**: only after every deck's notes are written. For each
    remembered deck with a non-empty `need_audio`, request ids in chunks of
    `AUDIO_BATCH` through `pull_audio` and hand each chunk to `sync_audio`.
    `pull_audio` returning `None` (no endpoint) marks that deck's remaining
    ids skipped (`audio_unavailable`), never an exception. Per-chunk
    `SyncError` is retried once like a pull, then recorded in `failures` and
    the remaining decks continue.
  - **Progress**: emits global, phase-scoped values through
    `on_progress(done, total, label)` — `label` is `sync.PHASE_NOTES`
    (`"Writing notes…"`) or `sync.PHASE_AUDIO` (`"Generating audio…"`),
    `done`/`total` cumulative across all decks within that phase; the audio
    phase's total is exact by then (it is the sum of `need_audio`). No
    server-provided text in labels.
  - **Result**: `{"decks": [...], "failures": [...]}` with the same per-deck
    keys as today plus `"audio_written"` and `"skipped_audio"` (audio phase
    outcome merged into the deck's result), so `result_message` keeps working.
- **Verify** (RED→GREEN): tests first — a two-phase router asserts that every
  `?audio=0` pull for all decks happened before the first
  `/api/anki-sync/audio` request, and that note count/deck/guid/tag shape
  equals the inline result of the same payload; a re-sync on a complete
  collection sends no audio ids at all; interrupting after phase 1 (audio route
  answering 500 once) leaves every note present, and the next `sync_all`
  requests audio only for the still-missing ids and creates no duplicates; a
  server ignoring `audio=0` (entries with `audioBase64`) reproduces today's
  inline write; `?speed=0.8` without regenerate puts audio only on new notes
  and sends `speed: 0.8` in the audio body; sets are scoped with `set` in the
  audio body; an audio 404 leaves notes and counts `skipped_audio`; progress
  calls carry the two labels with cumulative values. Then
  `python3 -m pytest tests -v`. Commit.

## Task 5 — Dialog wiring: two labels, determinate from the first entry

- **Files**: Modify `__init__.py` (the counts block :166–184, `create_dialog`,
  `update_dialog`, `task()` :170–200, `on_done` :210). Modify
  `tests/test_sync.py` (only if a label constant is asserted there today).
- **What changes**:
  - `task()` no longer fetches counts or builds a `ProgressTracker`: the dialog
    opens indeterminate with `"Preparing sync…"`, and the first `on_progress`
    call from `sync_all` sets the real maximum (update_dialog already calls
    `setMaximum` every time), so the bar is determinate from the first entry
    instead of sitting on `"Preparing sync…"`.
  - `update_dialog(done, total, label)` keeps `html.escape(label or
    PROGRESS_LABEL, quote=False)` (the label may still carry a server deck
    name in the fallback path) and the `" — %d/%d cards"` suffix.
  - `sync_all` is called with the two-phase arguments (`speed`, `force`,
    `regenerate_audio` unchanged) and `on_progress=update_dialog`.
  - `on_done` result dialog: unchanged counts line plus the AC9 note that an
    interrupted sync may still be missing audio and that re-running the sync
    fetches only what is missing (English-only string, like the rest).
- **Verify** (RED→GREEN): `python3 -m pytest tests -v` (the module stays
  importable outside Anki — no new `aqt` import), `python3 -c "import
  __init__"` is not required (guarded), and `bash build.sh` packages the same
  four files. Manually confirm the label/percent sequence in the real-Anki
  check of Task 6. Commit.

## Task 6 — Real-Anki regression check for the two-phase flow

- **Files**: Modify `tools/anki-addon-check/sync_check.py` and its
  `README.md` (the behavior list). No new dependency (`requirements.txt`
  unchanged).
- **What changes**: the script gains a fake HTTP layer (a module-level
  `opener` passed into `sync_all`) that serves the paged `?audio=0` pull, the
  set index and the audio endpoint, and asserts against a real collection:
  every note exists before the first audio POST; a second run requests no
  audio; a simulated interruption (audio route failing once) is repaired by
  the next run without duplicates; the Audio field carries the live
  `[sound:lls_<id>.mp3]` tag and the media file exists.
- **Verify**: `.venv/bin/python sync_check.py` (per its README) prints all
  checks green against a throwaway collection. Commit.

## Done vs plan

| Task | Commit | Status |
|---|---|---|
| 1 — text-only pull, 200-entry pages, per-entry progress | `b612a92` | done as planned |
| 2 — `sync_notes` + `sync_audio` writer split | `86efc10` | done; shared `_write_note` extracted from `sync_collection` so the dedup/deck/one-way logic has one implementation |
| 3 — `pull_audio` batched POST client | `5188a5b` | done as planned (batched POST, not the per-entry GET the spec drafted — the server shipped the batch) |
| 4 — two-phase `sync_all`, resume, fallback, progress | `804667d` | done as planned |
| 5 — dialog wiring, phase labels, result note | `b3beacc` | done; the AC9 note lives in `sync.result_message` (unit-testable) rather than in `on_done` |
| 6 — real-Anki regression for two phases | `c233a67` | done; cases 1–7 green on Anki 26.9.5, and two pre-existing broken cases (stale `German` field, legacy notetype fields) were repaired in the same file |

Deviations from the text of this plan, all deliberate:

- `sync_notes`/`sync_all` default `regenerate_audio` to **False**. The plan had
  them forward the dialog flag (which `__init__` always passes explicitly); a
  True default would have re-synthesized every entry on every re-sync and
  defeated AC4. `sync_collection` keeps its historical True default.
- The audio phase retries a failed chunk exactly **once** (`_retry_once` = two
  attempts), matching the existing set-pull retry; a first version retried
  twice and was caught by real-Anki case 7.
- The per-deck `"Writing <deck>…"` progress labels are replaced by the two
  phase labels (AC5); three existing `sync_all` tests were updated accordingly.
- `ProgressTracker` stays exported and tested but is no longer used by
  `__init__` (see non-choices).

## What this could break

- **The inline/fallback path** — `sync_collection` is untouched, but Task 4
  routes old-server deck payloads through it; the existing `SyncAllTests`
  (happy path, 404 sets, failing-set retry) are the guard and must stay green
  with their assertions unchanged except where progress labels moved.
- **Note-shape parity** — Task 2 re-implements the write loop for the notes
  phase. Any drift (guid, tag, deck move, `one_way` card drop, notetype
  upgrade) breaks dedup against `.apkg` imports. The new unit tests compare
  `sync_notes`'s output field-for-field with `sync_collection`'s on the same
  payload, and Task 6 re-checks it against Anki's own backend.
- **Media on re-sync** — phase 2 only ever writes `lls_<id>.mp3` through
  `write_media` (which trashes the old entry first), and never touches media
  for notes it did not request audio for.
- **Progress dialog** — the tracker indirection is removed from the flow; a
  regression shows as a bar that jumps or never reaches 100%. Guarded by the
  Task 4 progress test and the manual check.
- **Token handling** — no new logging site: the audio POST logs nothing per
  entry on the client; errors raised are the existing `SyncError` family.

## Verification plan (what validate-change will run)

1. `python3 -m pytest tests -v` — all suites, including the new
   `PullAudioTests`, `sync_notes`/`sync_audio` and two-phase `SyncAllTests`.
2. `python3 -m unittest discover -s tests` — the stdlib path the repo also
   supports.
3. `bash build.sh` — `dist/language-skill-up-sync.ankiaddon` still a plain ZIP
   with the four files at its root.
4. `tools/anki-addon-check/.venv/bin/python tools/anki-addon-check/sync_check.py`
   with the extended two-phase checks — the real-Anki guard.
5. Spec AC1–AC9 walked one by one against the test names that prove them.

## Self-interrogation

- **Riskiest step**: Task 4 — the ordering guarantee (all notes before any
  audio) plus the resume/fallback branches. Made smaller by Tasks 1–3 landing
  the primitives first, and by writing the ordering and resume tests before the
  orchestration body.
- **Deliberate non-choices**: no per-entry audio GET (the server shipped a
  batched POST; one request per 200 ids keeps the sync fast and the server
  log-neutral); no cancel button (out of scope, unchanged); no parallel audio
  requests (stdlib only, and the server pays TTS per entry anyway — sequential
  keeps the progress bar honest and Anki's background task simple); no
  `ProgressTracker` deletion (its tests remain valid and a fallback caller may
  still use it — removal is a separate cleanup, not part of this change); no
  config key, no `human_version` bump, no new dependency.
- **Independent verifiability**: Task 1 (params/progress), Task 2 (writer
  split), Task 3 (audio client), Task 4 (orchestration), Task 5 (UI), Task 6
  (real Anki) each stand alone — a reviewer can reject any one while its
  neighbours pass.
- **Spec coverage**: AC1/AC2/AC3/AC4 → Tasks 2 + 4; AC5 → Tasks 1 + 4 + 5;
  AC6 → Tasks 4 + 5; AC7 → Task 4 (inline fallback); AC8 → Tasks 1 + 4 (200
  pages, per-entry progress, no base64 in the notes phase); AC9 → Task 5.
  Every requirement names a file; no task maps to nothing.
- **Stranger test**: the two server-side contracts (`?audio=0` and the POST
  body/response) are quoted verbatim above, `need_audio`'s three rules are
  spelled out, and the exact result-dict keys are listed — an engineer who has
  never seen this conversation can implement each task.
