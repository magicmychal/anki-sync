# genau.academy Sync (Anki add-on)

Pulls your **global glossary** from the genau.academy app server into
desktop **Anki** — notes, card templates and sentence audio — with one menu
click. No AnkiConnect, no helper app: the add-on runs inside Anki and connects
*out* to the server with a bearer token, so it also works when the app is
deployed in the cloud.

Requires **Anki 2.1.50+** (desktop; Windows/macOS/Linux).

## Install

Download **genau-academy-sync.ankiaddon** from the `anki-addon-v*` GitHub
release of this repository (published automatically by CI on every push to
`main`), or straight from the app — **Settings → Anki Sync → Download the
add-on** (served at `/downloads/genau-academy-sync.ankiaddon`). To build
the package from this repository instead:

```sh
bash build.sh          # produces dist/genau-academy-sync.ankiaddon
```

In Anki: **Tools → Add-ons → Install from file…** and pick the downloaded
`.ankiaddon`. **Restart Anki** — add-ons are loaded once at startup, so the
new menu item only appears after the restart (the sync result screen reminds
you of this too).

## Pair once

1. In the app: **Settings → Anki Sync → Generate access token**. Copy the
   token — it is shown only once (the server stores only its SHA-256 hash).
2. In Anki: **Tools → Add-ons → genau.academy Sync → Config**. Set:
   - `token` — the access token from step 1
   - `serverUrl` — prefilled with the production deployment
     (`https://llm-language-stories.beetal-bebop.ts.net/`); change it only if
     you self-host the app elsewhere (e.g. `http://localhost:3000` for local
     development)

   Save the config.

## Sync

**Tools → Sync with genau.academy**. The sync runs in the background with
Anki's native **progress dialog** ("Downloading glossary… (i/N)", then
"Writing notes… (i/N)") — the download is paged (`?offset=&limit=`, 50
entries per page) so the bar advances while the server synthesizes the
sentence audio page by page; against an older server without paging the
bar stays indeterminate during the single pull.

The add-on downloads the glossary (`GET /api/anki-sync/glossary`, base64
sentence audio included, synthesized with your speaking-pace setting) and
writes the notes into the dated deck `genau.academy::German::<UTC date>`
with the notetype **genau.academy** — the exact same shape as the app's
`.apkg` export, so syncs and file imports dedup against each other.

**Deck placement:** every note the sync owns (the `ga_<id>` tag) has its
cards set to the dated payload deck on every sync — Anki otherwise follows
the notetype's pinned template deck, which lands cards in *Default* when the
notetype was created via Anki's GUI or imported from an `.apkg`. So the sync
itself moves its notes into the `genau.academy::…` structure, including
notes a previous sync misplaced. Notes without the `ga_` tag (`.apkg`
imports) are counted as already-present and never touched.

The result dialog reports **added / updated / already-present** counts and
**skipped audio** (entries whose server-side synthesis failed still land,
without audio). Re-syncs update the same cards — nothing is ever deleted
from Anki. A revoked or wrong token shows *"Token invalid or revoked —
generate a new one in Settings"*; revoke tokens any time in the app's Anki
Sync settings card (max 5 active per user).

## Card layout

Each card direction shows its own language's example sentence on the
**front** (the question side), so the context is visible immediately; the
**back** shows the other language and carries the audio — the audio (the
German sample sentence) plays only on the answer side:

- **Translation → Target** — front: `{{Translation}}` + italic `{{SentenceTrans}}`;
  back: the target word + italic `{{SentenceTarget}}` + `{{Audio}}`.
- **Target → Translation** — front: `{{Word}}` + italic `{{SentenceTarget}}` (no
  audio); back: `{{Translation}}` + italic `{{SentenceTrans}}` + `{{Audio}}`.

On every sync the add-on also **upgrades an existing "genau.academy"
notetype in place** — missing fields are added and the two templates are
reset to this layout (anything extra you added to the notetype is kept) — so
older installs pick up the current card layout on the next sync without
manually editing card templates.

## Development

The sync core (`sync.py`) is importable without Anki; the tests run against a
fake collection:

```sh
python3 -m pip install -r requirements-dev.txt
python3 -m pytest tests        # or: python3 -m unittest discover -s tests
```

Against a real (throwaway) Anki collection — the regression guard for card
placement, guid dedup and the notetype self-upgrade — see
`tools/anki-addon-check/README.md` (local only, not in CI).

Releases: `.github/workflows/ci.yml` runs the tests and builds the package on
every PR/push and (re)publishes `dist/genau-academy-sync.ankiaddon` as a
GitHub Release tagged `anki-addon-v<human_version from manifest.json>` on
pushes to `main`. The genau.academy app needs no copy of the package: its
`/downloads/genau-academy-sync.ankiaddon` URL redirects to
`releases/latest/download/genau-academy-sync.ankiaddon` here, and the
app's "latest add-on version" chip reads the `releases/latest` API — so the
newest release is live in the app as soon as CI publishes it.

The UI strings live in `__init__.py` and are English-only (Anki add-on
convention); every web-app string stays in the app's `src/shared/i18n/`
catalogs. This repository is self-contained — no imports from the Next.js app
(`llm-language-stories`).
