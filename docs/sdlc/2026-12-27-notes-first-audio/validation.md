# Validation: Notes-first Anki sync with on-demand audio (add-on side)

From: `plan.md` (2026-12-27) · Status: draft
Companion: llm-language-stories `docs/sdlc/2026-12-27-notes-first-audio/validation.md` (server side, shipped first).

Branch: `feature/notes-first-audio-sync` (base for the diff: `ca635f2`).
Commits: `b612a92` (task 1), `86efc10` (task 2), `5188a5b` (task 3),
`804667d` (task 4), `b3beacc` (task 5), `c233a67` (task 6).

## 1. Tests

```
$ python3 -m pytest tests -v
...
============================= 131 passed in 0.09s ==============================
exit 0
```

The stdlib runner agrees:

```
$ python3 -m unittest discover -s tests -q
Ran 131 tests in 0.037s
OK
```

45 tests are new for this change: `NotesFirstWriteTests` (8),
`PullAudioTests` (8), `NotesFirstSyncAllTests` (10), plus the `pull`/`pull_all`
audio-mode tests and the result-message note.

## 2. Build

```
$ bash build.sh
$ unzip -l dist/language-skill-up-sync.ankiaddon
     9358  __init__.py
    57015  sync.py
    12196  dialog.py
      106  config.json
      166  manifest.json
     5625  README.md
---------  6 files
```

`manifest.json` is untouched by this change (`human_version` stays 1.3.1 — the
bump came from an earlier branch commit, not this one).

## 3. Anki smoke test

The backend-level behaviour was verified against **Anki's own runtime
(26.9.5)** with the real-Anki check — cases 1–7 all pass:

```
$ PYTHONPATH=/Applications/Anki.app/Contents/Resources/app_packages \
    /Applications/Anki.app/Contents/Frameworks/Python.framework/Versions/3.13/bin/python3 \
    tools/anki-addon-check/sync_check.py
case 1 ok: cards land in the dated deck even with the model pinned to Default
case 2 ok: re-sync moves misplaced cards into the new dated deck
case 3 ok: untagged (guid-matched) notes are never moved
case 4 ok: model created by the sync is pinned to the payload deck
case 5 ok: old notetype templates are upgraded to the current layout on sync
case 6 ok: notes land before any audio, and a re-sync requests none
case 7 ok: an interrupted audio phase leaves the notes and the next run resumes
ALL OK
```

Two of those cases had been broken before this change and were repaired here:
case 3 wrote the retired `German` field, and case 5 built legacy templates over
the renamed fields (Anki refused the notetype).

**Not run (needs a human at the GUI):** installing the built `.ankiaddon` in
Anki, restarting, the Tools menu entry, the options dialog, and a live sync
against the production server with a real token. The collection-level
behaviour those steps would exercise is covered by the backend check above;
the interactive path is the outstanding manual step before release.

## 4. Acceptance criteria

| AC | Verdict | Evidence |
|---|---|---|
| AC1 — all N notes exist before any audio request, zero TTS in the note phase | **Pass** | `NotesFirstSyncAllTests::test_every_note_is_written_before_the_first_audio_request` (snapshots `len(col.notes)` at each audio call → `[3, 3]`, and every pull URL carries `audio=0`); real-Anki case 6 (`notes_at_audio == [2]`) |
| AC2 — audio only for notes that need it; existing notes keep Audio, text still updates | **Pass** | `NotesFirstWriteTests::test_sync_notes_is_idempotent_and_keeps_existing_audio_untouched`, `NotesFirstSyncAllTests::test_second_run_requests_no_audio_and_creates_no_duplicates`, `::test_speed_without_regenerate_only_fetches_audio_for_new_notes`, `NotesFirstWriteTests::test_sync_notes_counts_invalid_ids_and_updates_text_only`; real-Anki case 6 re-sync |
| AC3 — interruption keeps the notes, no duplicates, audio resumed | **Pass** | `NotesFirstSyncAllTests::test_a_broken_audio_phase_leaves_the_notes_and_the_next_run_resumes` (2 notes land, deck `skipped_audio == 2`, `failures` non-empty, next run requests exactly `["g1","g2"]`, still 2 notes), `NotesFirstWriteTests::test_sync_notes_resumes_missing_media_after_an_interruption`; real-Anki case 7 |
| AC4 — unchanged re-sync: zero TTS server-side | **Pass** | `NotesFirstSyncAllTests::test_second_run_requests_no_audio_and_creates_no_duplicates` asserts `calls == []` on the second run; real-Anki case 6 ("a re-sync requests none"). Server side records no usage for a text pull (see the server validation.md) |
| AC5 — determinate 0..N, advances from 0, distinct phase labels | **Pass** | `NotesFirstSyncAllTests::test_progress_reports_both_phases_with_cumulative_values` (`PHASE_NOTES` ends at `(3, 3)` across two decks from `deck_totals`, `PHASE_AUDIO` at `(3, 3)`), `PullAllTests::test_pull_all_pages_until_total` (per entry: `[(1,5),…,(5,5)]`), `SyncAllTests::test_progress_callback_gets_phase_labels`, `__init__.task` passes the upfront counts as `deck_totals` so the bar has a real total from the first entry instead of the old "Preparing sync…" freeze |
| AC6 — speed without regenerate: `?speed=` on the pull, audio only for new notes | **Pass** | `NotesFirstSyncAllTests::test_speed_without_regenerate_only_fetches_audio_for_new_notes` (re-sync at 0.8 requests nothing; a new word requests `{"ids": ["g3"], "speed": 0.8}`), `AnkiAudioSpeedTests::test_sync_all_forwards_options_to_pulls_and_writes` (every pull URL carries `speed=1.2&force=1`, both `sync_notes` calls get `regenerate_audio=False`) |
| AC7 — old server without the text-only param → inline fallback | **Pass** | `NotesFirstSyncAllTests::test_old_server_ignoring_audio_param_still_writes_audio_inline` (payload with `audioBase64` → media + `[sound:]` written by `sync_collection`, zero audio requests) |
| AC8 — thousands of words: 200-entry pages, no base64 in memory, per-entry progress | **Pass** | `PullAllTests::test_pull_sends_audio_param_only_when_text_only`, `::test_pull_all_page_limit_follows_the_mode` (text mode `limit=200`, inline mode `limit=50`, explicit limit wins), `NotesFirstSyncAllTests::test_audio_batches_are_chunked_at_the_server_cap` (206 ids → batches of 200 + 6), `NotesFirstWriteTests::test_sync_notes_matches_sync_collection_fields_without_audio` (phase 1 writes no media at all), `PullAllTests::test_pull_all_pages_until_total` (per-entry progress) |
| AC9 — result dialog counts unchanged, "nothing is ever deleted" footers, missing-audio note | **Pass** | `ResultMessageTests::test_result_message_points_at_a_re_run_when_audio_is_missing` (adds "Some audio is still missing — re-run the sync…" and keeps "nothing is ever deleted"; absent when nothing is missing), `::test_result_message_has_counts_and_restart_note` unchanged |

## 5. Security checklist

| Check | Verdict | Evidence |
|---|---|---|
| No secrets in the diff | **Pass** | `git diff ca635f2...HEAD` touches `sync.py`, `__init__.py`, `tests/test_sync.py`, `tools/anki-addon-check/*`, `docs/sdlc/*` only; no keys, tokens or private URLs added (`config.json` untouched) |
| Token never logged / never in an error message | **Pass** | The diff adds no `print()` and no log call; the only token uses are the `Authorization` header on `pull_audio` (same as `pull`) and function parameters |
| Token only in Anki's add-on config | **Pass** | No file-writing code added; `pull_audio` keeps the token in memory for one request |
| HTTPS enforced | **Pass** | `pull_audio` goes through the same `server_url` that `__init__` validates with `validate_server_url` before any request; no new URL entry point |
| Server responses validated before use | **Pass** | `pull_audio` filters response entries (`isinstance(entry, dict)`, `sanitize_entry_id`), drops non-string/absent ids, and never trusts a response id into a filename |
| No SSL-verification bypass | **Pass** | `git diff ca635f2...HEAD \| grep -iE "verify=False\|ssl\._create\|check_hostname"` → no match |
| No new dependencies | **Pass** | New imports: none (the diff only reorders existing ones); `requirements.txt` untouched; still stdlib + PyQt only |
| Public Anki APIs only | **Pass** | New code uses `col.media.have/trash_files/write_data` (already used by `write_media`), `col.find_notes`, `col.get_note`, `col.update_note`, `mw.taskman.run_on_main` — no `_`-prefixed modules |
| Collection mutations inside Anki operations | **Pass** | All writes go through `mw.col` inside the existing `run_in_background(..., uses_collection=True)` task; no raw SQL added |
| Threading unchanged | **Pass** | One background task; every dialog update still marshalled through `taskman.run_on_main` |

## 6. Verdict

**All green for the code paths exercised.** 131/131 unit tests, build OK, seven
real-Anki backend cases green on Anki 26.9.5, every acceptance criterion has
test evidence, and the security checklist has no open item.

**Outstanding manual step (not a failure):** the GUI smoke test — install the
built `.ankiaddon` in Anki, restart, run a real sync against the server with a
token, and watch the two phase labels. Recommend running it once before the
release that bumps `human_version`.

Ship decision (merge / keep on branch / discard) belongs to the user.
