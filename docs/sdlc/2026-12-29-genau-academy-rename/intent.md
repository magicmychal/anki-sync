# Intent: Rename Anki add-on from "Language Skill Up Sync" to "genau.academy Sync"

Author: Michal Pawlicki · Date: 2026-12-29 · Status: draft

## Problem

The main app (llm-language-stories) is being renamed to "genau.academy". The
visible display name changes are already done in the app. The Anki add-on
("Language Skill Up Sync") still uses the old branding throughout — display
names in the UI, code identifiers (`lls-` prefixes), package names, deck
names, notetype names, and test references. This creates an inconsistent
user experience: the app is "genau.academy" but the Anki add-on still says
"Language Skill Up".

## Proposed outcome

After this change, the Anki add-on is fully rebranded to "genau.academy":

- Display names show "genau.academy" in all UI elements (menu items, dialog
  titles, progress messages, config paths).
- Code identifiers use the `ga-` prefix instead of `lls-` (GUID scopes,
  headers, caller keys, temp files).
- Package and manifest use `genau_academy_sync` / `genau-academy-sync`.
- Deck names use the `genau.academy::` prefix instead of `Language Skill Up::`.
- Notetype is renamed from "LL Language Stories" to "genau.academy".
- All tests and tools are updated to match.

**Critical: Existing Anki users must not lose their data.** The rename
changes deck names and GUID prefixes, which would orphan existing cards.
A migration strategy must execute automatically on first sync with the new
version to:

1. Detect old-format data (lls- GUIDs, "Language Skill Up::" deck names)
2. Rename decks from "Language Skill Up::" to "genau.academy::"
3. Update note GUIDs from "lls-" hash to "ga-" hash
4. Rename the notetype from "LL Language Stories" to "genau.academy"
5. Maintain backward compatibility during transition

## Affected parts of the app

Add-on (this repo):

- `sync.py` — module docstring, `MODEL_NAME`, GUID scopes (`lls-glossary`,
  `lls-set:<id>`), header `X-LLS-Addon-Version`, deck name prefixes,
  notetype name, media file naming (`lls_<id>.mp3`), tags (`lls_<id>`).
- `dialog.py` — window titles, menu paths, `PREVIEW_CALLER`, temp files
  (`lls-preview.mp3`).
- `__init__.py` — menu labels, progress labels, window titles.
- `manifest.json` — package name, display name.
- `build.sh` — output filename.
- `.github/workflows/ci.yml` — artifact name, release title.
- `config.json` — serverUrl default.
- `tests/test_sync.py` — all test references to old names/identifiers.
- `tools/anki-addon-check/sync_check.py` — regression check references.

Server (llm-language-stories repo, companion change):

- The server must also be updated to expect `ga-` GUIDs, `X-GA-Addon-Version`
  header, and `genau.academy::` deck names. This is a separate change in the
  other repo.

Systems: Anki public API (`mw.col`, `col.models`, `col.decks`), add-on
HTTP client (urllib).

## Constraints

- **No new dependencies** — Python stdlib only, PyQt for the dialog.
- **Nothing is ever deleted from Anki** — migration renames/updates in
  place; no notes, cards, or media are removed.
- **Backward compatibility** — existing users with old-format data must
  have their data migrated automatically on first sync with the new add-on
  version. Old add-on versions must continue to work against the old server
  until users upgrade.
- **Note-shape parity** — the add-on must stay in lockstep with the app's
  `.apkg` export. Both repos must change together.
- **HTTPS only** — the bearer token is never logged or exposed.
- **Guard all `aqt`/`anki` imports** — modules stay importable outside Anki.
- **Never bump `human_version`** without explicit user request.
- **Changelog** — every user-visible change gets an entry.

## Out of scope

- We are NOT changing the server-side API routes or endpoints in this repo
  (those are in llm-language-stories).
- We are NOT changing the sync logic, two-phase flow, or audio handling.
- We are NOT bumping `human_version` (release-only, explicit request).
- We are NOT adding new features — this is purely a rename/rebrand.

## Open questions

- **Migration timing**: Should migration happen automatically on first sync,
  or should there be a one-time migration prompt/dialog?
- **GUID migration strategy**: When changing GUIDs from `lls-` to `ga-`, do
  we update existing notes' GUIDs in place, or create new notes and delete
  old ones? (The "nothing is ever deleted" rule suggests in-place update.)
- **Deck name migration**: Anki decks are hierarchical ("genau.academy::German::date").
  When renaming "Language Skill Up::German::date" to "genau.academy::German::date",
  do we rename the parent deck too, or only the leaf?
- **Notetype migration**: The notetype "LL Language Stories" has an ID
  (`MODEL_ID = 1700000000001`). When renaming to "genau.academy", do we
  keep the same ID (in-place rename) or create a new notetype?
- **Backward compatibility window**: How long do we support old-format
  data? Should the migration be one-way (old data becomes new format) or
  should we support both formats simultaneously?
- **Server coordination**: The server must accept both old (`lls-`) and new
  (`ga-`) GUID formats during transition, or the add-on must send both?

## Source

- Conversation with Michal Pawlicki, 2026-12-29 (rename of llm-language-stories
  to genau.academy, need to sync the Anki add-on rename).
