# Spec: Rename Anki add-on to "genau.academy Sync"

From: `intent.md` (2026-12-29) · Status: draft

## Acceptance criteria

- AC1 — **Given** the add-on is installed and the user opens Anki's Tools menu,
  **When** they look at the menu, **Then** it shows "Sync with genau.academy"
  instead of "Sync with Language Skill Up".
- AC2 — **Given** the add-on syncs data, **When** notes are written to Anki,
  **Then** they use the notetype "genau.academy" (not "LL Language Stories"),
  decks prefixed with "genau.academy::" (not "Language Skill Up::"), GUIDs
  with "ga-" prefix (not "lls-"), tags with "ga_<id>" (not "lls_<id>"), and
  media files named "ga_<id>.mp3" (not "lls_<id>.mp3").
- AC3 — **Given** a user has existing data in Anki from a previous version of
  the add-on (old deck names, old GUIDs, old notetype), **When** they sync
  with the new version, **Then** their existing data is automatically migrated
  to the new format (decks renamed, GUIDs updated, notetype renamed) without
  data loss.
- AC4 — **Given** the add-on makes HTTP requests to the server, **When** it
  sends headers, **Then** it uses "X-GA-Addon-Version" (not "X-LLS-Addon-Version").
- AC5 — **Given** the add-on is packaged, **When** the build runs, **Then** the
  output file is "genau-academy-sync.ankiaddon" (not "language-skill-up-sync.ankiaddon")
  and the manifest package is "genau_academy_sync".
- AC6 — **Given** the CI workflow runs, **When** it publishes a release, **Then**
  the artifact and release title use "genau.academy" branding.
- AC7 — **Given** all tests run, **When** they execute, **Then** they pass with
  the new identifiers (no references to old names remain).

## Technical requirements

### Display names (user-visible strings)

| File | Current | New | Lines |
|------|---------|-----|-------|
| `sync.py` | `"""Language Skill Up Sync — the sync core` | `"""genau.academy Sync — the sync core` | 1 |
| `sync.py` | `MODEL_NAME = "LL Language Stories"` | `MODEL_NAME = "genau.academy"` | 44 |
| `dialog.py` | `"""Language Skill Up Sync — the sync options dialog` | `"""genau.academy Sync — the sync options dialog` | 1 |
| `dialog.py` | `"Tools \\u2192 Add-ons \\u2192 Language Skill Up Sync \\u2192 Config."` | `"Tools \\u2192 Add-ons \\u2192 genau.academy Sync \\u2192 Config."` | 63 |
| `dialog.py` | `self.setWindowTitle("Sync with Language Skill Up")` | `self.setWindowTitle("Sync with genau.academy")` | 127 |
| `dialog.py` | `"Open Tools \\u2192 Add-ons \\u2192 Language Skill Up Sync \\u2192 Config "` | `"Open Tools \\u2192 Add-ons \\u2192 genau.academy Sync \\u2192 Config "` | 213 |
| `__init__.py` | `"""Language Skill Up Sync — Anki add-on` | `"""genau.academy Sync — Anki add-on` | 1 |
| `__init__.py` | `MENU_LABEL = "Sync with Language Skill Up"` | `MENU_LABEL = "Sync with genau.academy"` | 31 |
| `__init__.py` | `PROGRESS_LABEL = "Syncing with Language Skill Up…"` | `PROGRESS_LABEL = "Syncing with genau.academy…"` | 32 |
| `__init__.py` | `progress_dialog.setWindowTitle("Sync with Language Skill Up")` | `progress_dialog.setWindowTitle("Sync with genau.academy")` | 134 |
| `manifest.json` | `"name": "Language Skill Up Sync"` | `"name": "genau.academy Sync"` | 3 |

### Code identifiers (internal, not user-visible)

| File | Current | New | Lines |
|------|---------|-----|-------|
| `sync.py` | `scope = "lls-glossary" if set_id is None else "lls-set:" + set_id` | `scope = "ga-glossary" if set_id is None else "ga-set:" + set_id` | 75 |
| `sync.py` | `return "lls-" + hashlib.sha1(...)` | `return "ga-" + hashlib.sha1(...)` | 77 |
| `sync.py` | `headers["X-LLS-Addon-Version"] = addon_version` | `headers["X-GA-Addon-Version"] = addon_version` | 413, 439, 470, 553, 609 |
| `sync.py` | `tag = "lls_%s" % entry_id` | `tag = "ga_%s" % entry_id` | 833, 911 |
| `sync.py` | `audio_file = "lls_%s.mp3" % entry_id` | `audio_file = "ga_%s.mp3" % entry_id` | 918, 985, 1028 |
| `sync.py` | `deck_name = payload.get("deck") or "Language Skill Up"` | `deck_name = payload.get("deck") or "genau.academy"` | 879, 964, 1270 |
| `sync.py` | `col.find_notes("tag:lls_%s" % entry_id)` | `col.find_notes("tag:ga_%s" % entry_id)` | 1015 |
| `dialog.py` | `PREVIEW_CALLER = "lls-sync-preview"` | `PREVIEW_CALLER = "ga-sync-preview"` | 49 |
| `dialog.py` | `path = namedtmp("lls-preview.mp3")` | `path = namedtmp("ga-preview.mp3")` | 306 |

### Package & manifest

| File | Current | New | Lines |
|------|---------|-----|-------|
| `manifest.json` | `"package": "language_skill_up_sync"` | `"package": "genau_academy_sync"` | 2 |
| `build.sh` | `out="dist/language-skill-up-sync.ankiaddon"` | `out="dist/genau-academy-sync.ankiaddon"` | 11 |
| `build.sh` | `# Packages the add-on into dist/language-skill-up-sync.ankiaddon` | `# Packages the add-on into dist/genau-academy-sync.ankiaddon` | 1 |
| `.github/workflows/ci.yml` | `name: language-skill-up-sync.ankiaddon` | `name: genau-academy-sync.ankiaddon` | 33 |
| `.github/workflows/ci.yml` | `path: dist/language-skill-up-sync.ankiaddon` | `path: dist/genau-academy-sync.ankiaddon` | 34 |
| `.github/workflows/ci.yml` | `asset="dist/language-skill-up-sync.ankiaddon"` | `asset="dist/genau-academy-sync.ankiaddon"` | 52 |
| `.github/workflows/ci.yml` | `--title "Language Skill Up Sync ${version}"` | `--title "genau.academy Sync ${version}"` | 56 |

### Deck names & notetype

| File | Current | New | Lines |
|------|---------|-----|-------|
| `sync.py` | `"""Strip the 'Language Skill Up::<Lang>::' prefix` | `"""Strip the 'genau.academy::<Lang>::' prefix` | 264 |
| `sync.py` | `Deck names come from the server as 'Language Skill Up::German::...'` | `Deck names come from the server as 'genau.academy::German::...'` | 266-267 |
| `sync.py` | `"""The "LL Language Stories" notetype` | `"""The "genau.academy" notetype` | 673 |
| `sync.py` | `"Language Skill Up::<Language>::<date>" deck instead of Default` | `"genau.academy::<Language>::<date>" deck instead of Default` | 805 |
| `sync.py` | `deck_name = payload.get("deck") or "Language Skill Up"` | `deck_name = payload.get("deck") or "genau.academy"` | 879, 964, 1270 |

### Config

| File | Current | New | Lines |
|------|---------|-----|-------|
| `config.json` | `"serverUrl": "https://llm-language-stories.beetal-bebop.ts.net/"` | `"serverUrl": "https://genau.academy.beetal-bebop.ts.net/"` (or user's actual new URL) | 2 |

## Migration strategy

### Overview

The rename changes deck names, GUID prefixes, and notetype names. Without
a migration, existing users would have orphaned cards. The migration
executes automatically on first sync with the new add-on version.

### Migration phases

#### Phase 1: Detect old format

Before syncing, check if the collection contains old-format data:

- Decks with prefix "Language Skill Up::"
- Notetype named "LL Language Stories"  
- Notes with GUIDs starting with "lls-"
- Notes with tags starting with "lls_"

#### Phase 2: Migrate notetype

If notetype "LL Language Stories" exists:
1. Rename it to "genau.academy" (keep same model ID `1700000000001`)
2. This is an in-place rename — field ords, templates, and GUIDs stay the same

#### Phase 3: Migrate decks

For each deck with prefix "Language Skill Up::":
1. Rename to "genau.academy::" + rest of path
2. Example: "Language Skill Up::German::2026-12-27" → "genau.academy::German::2026-12-27"
3. Use Anki's deck rename API to preserve deck structure

#### Phase 4: Migrate note GUIDs

For each note with a GUID starting with "lls-":
1. Extract the hash part (after "lls-")
2. Compute new GUID: "ga-" + same hash
   - Wait: the GUID is content-based. The hash includes the scope ("lls-glossary"
     or "lls-set:<id>"). So we need to recompute with the new scope.
3. Update the note's GUID in place

Actually, let me reconsider. The GUID formula is:
```
payload = json.dumps([scope, MODEL_ID, word], separators=(",", ":"))
guid = "lls-" + hashlib.sha1(payload.encode("utf-8")).hexdigest()
```

Where `scope` is "lls-glossary" or "lls-set:<set_id>".

To migrate, we need to:
1. For each note with "lls-" GUID, extract the word from the note's Word field
2. Determine the scope (glossary vs set) — this is tricky because we don't
   know which set the note belongs to from the GUID alone
3. Recompute the GUID with the new scope ("ga-glossary" or "ga-set:<id>")

**Alternative approach**: Instead of trying to reverse-engineer the scope,
we can store a migration flag and recompute GUIDs during the next sync when
we have the full payload information.

#### Phase 5: Migrate tags and media

For each note with tags starting with "lls_":
1. Replace "lls_" prefix with "ga_" in all tags

For each media file named "lls_<id>.mp3":
1. Rename to "ga_<id>.mp3"
2. Update the Audio field in notes that reference it

### Backward compatibility

During transition, the add-on should:

1. **Detect old format** and migrate automatically on first sync
2. **Support both formats** in the GUID lookup — when searching for existing
   notes, check both "ga-" and "lls-" GUIDs
3. **One-way migration** — once migrated, old format is no longer used

### Migration execution

The migration runs as part of the normal sync flow:

```
sync_all()
  → migrate_collection_if_needed(col)  # NEW: check and migrate old format
  → pull data from server
  → sync notes (with new format)
```

The `migrate_collection_if_needed` function:
1. Checks for old-format markers (decks, notetype, GUIDs, tags)
2. If found, performs all migrations
3. Sets a flag so migration doesn't run again

## API / schema changes

### HTTP headers

- `X-LLS-Addon-Version` → `X-GA-Addon-Version`

### GUID format

- Old: `lls-<sha1hash>` where scope is "lls-glossary" or "lls-set:<id>"
- New: `ga-<sha1hash>` where scope is "ga-glossary" or "ga-set:<id>"

### Tags

- Old: `lls_<id>`
- New: `ga_<id>`

### Media files

- Old: `lls_<id>.mp3`
- New: `ga_<id>.mp3`

### Deck names

- Old: `Language Skill Up::<Language>::<date>` or `Language Skill Up::<Language>::<set-name>`
- New: `genau.academy::<Language>::<date>` or `genau.academy::<Language>::<set-name>`

### Notetype

- Old: "LL Language Stories" (MODEL_ID: 1700000000001)
- New: "genau.academy" (MODEL_ID: 1700000001 — same ID, in-place rename)

## Env vars and config

- `config.json` `serverUrl` stays the same for now (`https://llm-language-stories.beetal-bebop.ts.net/`) — will be updated later
- `manifest.json` `human_version` WILL be bumped to trigger the 426 upgrade gate on the server
- No new env vars

## Security/data considerations

- Bearer token handling unchanged
- HTTPS enforcement unchanged
- Entry ID validation unchanged
- HTML escaping unchanged
- **Migration safety**: The migration only renames/updates in place. Nothing
  is deleted. If migration fails partway, the collection remains in a
  consistent state (some items old, some new — both work with the new add-on
  due to backward compatibility checks).

## Edge cases

1. **User has both old and new format data**: Migration should handle this
   gracefully — migrate old to new, don't duplicate.
2. **Migration interrupted**: If Anki crashes during migration, the next sync
   should detect partial migration and complete it.
3. **Server still sending old deck names**: The server must be updated in
   lockstep. The add-on should handle both old and new deck names from the
   server during transition.
4. **User has manually created decks with similar names**: Migration should
   only touch decks that match the exact old prefix "Language Skill Up::".
5. **Notes imported via .apkg with old GUIDs**: These ARE migrated as well.
   They will be found by content/word matching during sync and updated to
   the new format (new GUID, new tag).
6. **Large collections**: Migration should be efficient — batch operations
   where possible.

## Resolved decisions

1. **GUID migration complexity**: RESOLVED — Recompute GUIDs during sync when
   we have the full payload. Notes are found by tag (`lls_<id>`), not by GUID,
   so the scope doesn't need to be reverse-engineered.

2. **Deck rename API**: RESOLVED — Use Anki's deck rename API
   (`col.decks.rename`). Hierarchical names are supported.

3. **Notetype rename**: RESOLVED — Rename in place while keeping the same
   model ID (`1700000000001`). Field ords, templates, and notes keep content.

4. **Media file rename**: RESOLVED — Read, write new file, keep old file
   (per "nothing is ever deleted" rule). Old files become orphaned but
   harmless.

5. **Server coordination**: RESOLVED — Server and add-on changes ship
   **simultaneously**. The server must accept `ga-` GUIDs and
   `X-GA-Addon-Version` header at the same time the new add-on is released.

6. **Backward compatibility window**: RESOLVED — The `human_version` bump
   triggers the 426 upgrade gate. Old add-ons will be forced to upgrade.
   During transition, the new add-on can read both old and new formats.

7. **.apkg-imported notes**: RESOLVED — Notes imported via .apkg with old
   GUIDs ARE migrated as well. They will be found by content/word matching
   during sync and updated to the new format.
