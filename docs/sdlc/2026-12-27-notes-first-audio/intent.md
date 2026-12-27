# Intent: Notes-first Anki sync with on-demand audio

Author: Michal Pawlicki · Date: 2026-12-27 · Status: approved

## Problem

In the originator's own words: "it takes long time to create the audio… in
case of interruption at least we sync the notes itself."

Today every glossary page pull makes the server synthesize TTS for all 50
entries of the page before the response is sent
(llm-language-stories `src/app/api/anki-sync/glossary/route.ts`), so no note of
that page can be written until its audio is ready. The first page shows as a
frozen "Preparing sync…" for minutes (progress is only reported per completed
page, `sync.py` `pull_all`), then the bar jumps to 50/x. Audio is generated
even for cards already in Anki and then discarded unless "Regenerate all
audio" is ticked (`sync.py:764`), and with the uncached cloud TTS backends
(Mistral/Google/Gemini) every re-sync re-pays full synthesis for the whole
glossary. An interruption during a pull loses that page's notes entirely.

## Proposed outcome

After this, the user clicks "Sync with Language Skill Up" and all glossary
notes are written to Anki quickly from a text-only pull (progress counts per
card from 0). Audio is fetched in a second, on-demand phase afterwards, only
for notes that need it (new cards — or all cards when "Regenerate all audio"
is ticked). Interrupting the sync at any point leaves the notes synced;
re-syncing is idempotent and performs zero server-side TTS when nothing changed.

Observable behavior:

- Syncing N words completes the note-writing phase in seconds, not minutes.
- The progress dialog shows distinct phases ("Writing notes…", then
  "Generating audio…") with per-entry progress in both, starting at 0.
- A re-sync with no new/changed words synthesizes no audio and bills no TTS
  characters; the flat sync fee is not multiplied by audio work.
- "Overwrite speed" without "Regenerate all audio" applies the new speed only
  to new cards and does not generate-and-discard audio for existing cards.
- An interrupted sync leaves all already-written notes in Anki; nothing is ever
  deleted; re-running the sync resumes where it stopped.

## Affected parts of the app

Add-on (this repo):

- `sync.py` — pull functions and `sync_all`/`sync_collection`: two-phase
  flow (text-only pull → write notes → audio phase), per-entry progress during
  download, audio fetch + media write + Audio-field update in phase two.
- `__init__.py` — progress dialog phase labels, grand-total computation across
  both phases.
- `dialog.py` — options semantics (speed/regenerate) mapped onto the phases.
- `tests/test_sync.py` — fake-collection tests for the new flow.

Server (llm-language-stories repo, own intent folder there — ships first):

- `src/app/api/anki-sync/glossary/route.ts` — a text-only mode (no TTS in the
  pull) selected by an additive param; paging up to the server's max 200.
- A new token-authed on-demand audio endpoint (per entry or batched) that
  calls the existing `speak()` path with its cache, budget check and usage
  recording.
- Billing: `recordAnkiSyncFlatFee` semantics (per pull request today) and
  `billedChars` (billed even on local cache hits today).

Systems: Anki public API (`mw.col`, 2.1.50+), add-on HTTP client (urllib),
Next.js route handlers + the Python TTS service and its disk LRU cache.

## Constraints

- Note-shape parity with the app's `.apkg` export stays exact: model
  "LL Language Stories", the five fields, dated deck naming, content-based
  guids, `lls_<id>` tags, media file name `lls_<id>.mp3`. The Audio field
  keeps its live `[sound:...]` tag; text fields stay HTML-escaped with
  `[sound:` defused.
- Nothing is ever deleted from Anki; re-syncs update existing notes only.
- HTTPS only; the bearer token is never logged or exposed; `__init__.py` and
  `dialog.py` stay importable outside Anki; Anki 2.1.50+ public API only;
  stdlib + PyQt only, no new dependencies.
- Backward compatibility: released add-ons must keep working — new server
  behavior only behind additive request params; the 426 version gate already
  forces add-on upgrades, but old add-ons against the new server must still
  get a working sync (inline `audioBase64` behavior) until they upgrade.
- Server rules: append-only DB migrations, read-aloud text never logged
  (length only), CHANGELOG entry for user-visible changes, new config via
  `.env` + zod in `lib/config.ts`.

## Out of scope

- We are NOT doing permanent server-side audio storage (the "store generated
  audio on the server" option) in this change — it may be revisited later.
- We are NOT changing the `.apkg` export shape, the options dialog design, or
  listening-session audio.
- We are NOT adding a cancel button or changing AnkiWeb sync behavior.

## Open questions

- Audio endpoint shape: per-entry `GET /api/anki-sync/audio?id=…` vs a batched
  POST for a page of ids; rate limiting (`TTS_RATE_PER_MINUTE`) and budget
  (`assertAnkiSyncTtsBudget`) on the new endpoint; failure semantics per
  entry (entry lands without audio, sync continues — as today).
- Should the flat fee move from per-page-pull to per-sync or per-synthesis?
- Text-only pull page size: raise the add-on's `PULL_PAGE_LIMIT` from 50 to the
  server max 200?
- Do old add-ons keep getting inline `audioBase64` (server detects absence of
  the new param), or does the 426 gate make that moot?
- Progress totals: grand total must cover both phases (notes + audio entries)
  so the bar stays determinate 0–100%.
- Behavior when audio is disabled in the app settings: notes-only sync, audio
  phase skipped with a clear label.

## Source

- Conversation with Michal Pawlicki, 2026-12-27 (screenshots of the sync
  progress dialog and Anki's automatic backup; analysis of the glossary pull
  and TTS/billing code in llm-language-stories).
