# Anki add-on sync check (local, not in CI)

Regression guard for the sync add-on (`sync.py` at the repository root),
complementing the app repository's `tools/anki-import-check/` (which guards
the `.apkg` export): it runs the
add-on's `sync_collection` against a **throwaway collection created with
Anki's own backend** (the official `anki` wheel) and asserts the
anki-sync-deck-progress behaviour with a real collection:

- with the "LL Language Stories" notetype pre-existing and pinned to Default
  (the regression case — a template `did` beats the deck id passed to
  `add_note`), synced cards still land in `Language Skill Up::German::<date>`;
- a re-sync moves cards left in Default into the new dated deck;
- `.apkg`-imported notes (same guid, no `lls_` tag) are never moved;
- `on_progress` fires once per entry;
- a notetype created by an old release (pre-2026-11-07 templates) is upgraded
  in place on sync to the current card layout (anki-card-front-context:
  sentence on each card front, `{{Audio}}` only in the backs);
- notes-first-audio: `sync_all` writes every note before the first audio
  request (the pulls carry `?audio=0`), an unchanged re-sync makes no audio
  request at all, and a sync interrupted in the audio phase keeps every note —
  the next run fetches only the missing audio and creates no duplicates.

Local-only by decision (same ADRs as the app repository's
`tools/anki-import-check/`): **not** run
in CI and the wheel is **not** installed in any Docker image. Run it before
shipping any change to the add-on's sync core.

## Setup (once)

```sh
cd tools/anki-addon-check
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

## Run

```sh
tools/anki-addon-check/.venv/bin/python tools/anki-addon-check/sync_check.py
```

`anki==25.07` needs a Python the wheel still publishes for (3.9–3.12). On a
machine with only a newer interpreter, run the same script against the Anki
application's own runtime — that is the most realistic check anyway, since it
uses the exact Anki build the user runs (macOS path shown; adjust the version):

```sh
PYTHONPATH=/Applications/Anki.app/Contents/Resources/app_packages \
  /Applications/Anki.app/Contents/Frameworks/Python.framework/Versions/3.13/bin/python3 \
  tools/anki-addon-check/sync_check.py
```

Exit 0 = all cases passed. When a new Anki release lands: bump `anki==…` in
`requirements.txt`, re-run, and also run once against the newest wheel
(`pip install --upgrade anki` in a scratch venv) — the card-placement
precedence is exactly the kind of thing Anki can change between releases.
