# AGENTS.md

Guidance for AI coding agents (Claude Code, Vibe, and similar) working in this
repository.

## Commands

```sh
python3 -m pip install -r requirements-dev.txt
python3 -m pytest tests -v          # unit tests (fake collection, no Anki needed)
python3 -m unittest discover -s tests  # alternative: stdlib unittest
bash build.sh                        # produces dist/language-skill-up-sync.ankiaddon
```

Against a real (throwaway) Anki collection — the regression guard for card
placement, guid dedup and the notetype self-upgrade — see
`tools/anki-addon-check/README.md` (local only, not in CI).

Requires Python 3.9+ (Anki's bundled Python). No separate server to run: the
add-on lives inside Anki.

## Architecture

Anki add-on ("Language Skill Up Sync"): pulls the user's glossary from the
Language Skill Up app server into desktop Anki — notes, card templates and
sentence audio — with one menu click. No AnkiConnect, no helper app: the
add-on runs inside Anki and connects *out* to the server with a bearer token.

- **`__init__.py`** — add-on entry point. Sets up the Tools menu action,
  reads the add-on config (`serverUrl`, `token`), shows the sync options
  dialog, and runs the sync as a background task with Anki's native progress
  dialog (`mw.taskman.with_progress`). All `aqt` imports are guarded so the
  module stays importable outside Anki (for tests). UI strings are
  English-only (Anki add-on convention).
- **`sync.py`** — the sync core. Importable without Anki. Pulls the glossary
  (`GET /api/anki-sync/glossary`, paged with `?offset=&limit=`) over HTTPS
  with a bearer token, and writes notes into the collection natively via
  `mw.col` — no direct SQLite access. Note-shape parity with the app's
  `.apkg` export is the point: model "LL Language Stories", the dated deck,
  five fields (Word/Translation/SentenceTarget/SentenceTrans/Audio),
  content-based guids, `lls_<id>` tags — so add-on syncs and .apkg imports
  dedup against each other. Nothing is ever deleted from Anki. Field text is
  HTML-escaped and `[sound:` tags are defused (OWASP L2) before writing.
- **`dialog.py`** — the sync options dialog (speed/overwrite/regenerate
  choices, "Play sample" audio preview). Stock Qt widgets and Anki's native
  palette only. Also importable without Anki (guarded imports).
- **`config.json`** — default add-on config schema (`serverUrl`, `token`).
- **`manifest.json`** — package metadata; `human_version` is the single
  source of truth for the add-on version (also served by the app as the
  "latest" version). `min_point_version: 50` pins Anki 2.1.50+.
- **`build.sh`** — packages the add-on into `dist/language-skill-up-sync.ankiaddon`
  (a plain ZIP with `__init__.py` at its root). No toolchain.
- **`tests/test_sync.py`** — unit tests against a fake collection.
- **`tools/anki-addon-check/`** — local-only regression check against a real
  Anki collection (not in CI).
- **`.github/workflows/ci.yml`** — runs tests + build on every PR/push;
  publishes the .ankiaddon as a GitHub Release tagged
  `anki-addon-v<human_version>` on pushes to `main`.

## Rules that matter

- **Counter-based sync progress.** All actions in the Anki sync must use
  counter-based progress (`done`/`total`). If an action has no meaningful
  count, define one or explicitly surface that limitation; never leave an
  unexplained indeterminate pause. Archive progress is shown only when the
  server returns archive data, not on a 404 fallback.
- **Never log or expose the bearer token.** It lives only in Anki's add-on
  config (via `mw.addonManager`). Never `print()` it, never include it in
  error messages, never write it to any file the add-on creates.
- **HTTPS only.** The `serverUrl` config defaults to an `https://` URL.
  Never add `verify=False` or any SSL verification bypass.
- **Note-shape parity with the app.** The model name, field names, deck
  naming, guid scheme, and tag format in `sync.py` must match the app's
  `.apkg` export (`src/lib/ankiExport.ts` in the llm-language-stories repo).
  If the app changes its export shape, this repo must change in lockstep.
- **Nothing is ever deleted from Anki.** Re-syncs update existing notes;
  they never remove notes, cards, or media.
- **HTML-escape all field text.** Anki renders fields as HTML in a
  JS-capable webview. Text fields must be HTML-escaped (`& < > " '`) and
  `[sound:` tags defused before `\n` → `<br>`. The Audio field is built
  separately and keeps its live `[sound:...]` tag.
- **Guard all `aqt`/`anki` imports.** Both `__init__.py` and `dialog.py`
  must remain importable outside Anki (for pytest). Wrap imports in
  `try/except ModuleNotFoundError`.
- **Use only public Anki APIs.** No private/undocumented `anki` or `aqt`
  modules. Minimum version is Anki 2.1.50 (`min_point_version: 50` in
  `manifest.json`).
- **Changelog**: every user-visible change gets an entry in the commit
  message referencing the SDLC change folder (when following the SDLC
  chain). Never bump `human_version` in `manifest.json` on your own — it
  changes only when the user explicitly asks for a release.
- **No new dependencies without asking.** The add-on must run with only
  what Anki bundles (Python stdlib + PyQt). Any new `import` of a
  non-stdlib package must be proposed and approved first.

## SDLC chain

This repo follows the SDLC chain enforced by `.vibe/hooks/sdlc-gate.py`:
code edits are denied unless the current branch has an approved
`docs/sdlc/*-<slug>/plan.md`. The chain:

```
refine-idea → gather-requirements → research-options → plan-implementation
→ implement-change → validate-change
```

- **Bug fixes** on `fix/*` or `hotfix/*` branches skip the plan requirement.
- **Escape hatch**: start Vibe with `SDLC_GATE=0` to disable the gate for
  the session.
- Artifacts live in `docs/sdlc/YYYY-MM-DD-<slug>/`: `intent.md`, `spec.md`,
  `research.md` (optional), `plan.md`, `validation.md`. Each starts as
  `Status: draft`; the human flips it to `Status: approved`.

## Things the agent gets wrong

- Never bump `human_version` in `manifest.json` without asking first.
- Never add a Python package dependency without asking first. The add-on
  must work with only Anki's bundled Python + PyQt.
- Never commit real tokens or secrets. `config.json` holds only defaults.
- Never break note-shape parity with the app's `.apkg` export unilaterally —
  coordinate with the llm-language-stories repo.
- Never use private Anki APIs (`_`-prefixed modules). Stick to the public,
  documented API surface.
