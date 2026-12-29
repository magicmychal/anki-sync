# Plan: Rename Anki add-on to "genau.academy Sync"

Goal: rebrand the Anki add-on from "Language Skill Up Sync" to "genau.academy Sync"
across all display names, code identifiers, package metadata, deck names, notetype
names, and tests — with an automatic migration that preserves all existing user data.

From: `spec.md` (2026-12-29) · Status: draft

Spec: `docs/sdlc/2026-12-29-genau-academy-rename/spec.md` (Status: draft).

Global constraints (copied from the spec):

- **No new dependencies** — Python stdlib only, PyQt for the dialog.
- **Nothing is ever deleted from Anki** — migration renames/updates in place.
- **Backward compatibility** — existing users' data is migrated automatically
  on first sync; the new add-on can also read old-format data during transition.
- **Note-shape parity** — must stay in lockstep with the app's `.apkg` export
  (companion change in llm-language-stories repo).
- **HTTPS only** — bearer token never logged or exposed.
- **Guard all `aqt`/`anki` imports** — modules stay importable outside Anki.
- **Never bump `human_version`** without explicit user request.
- **Anki 2.1.50+ public API only** (`min_point_version: 50` unchanged).

Branch: `feature/genau-academy-rename` — every task commits here.

## Identifier mapping (old → new)

| Category | Old | New |
|----------|-----|-----|
| Display name | "Language Skill Up Sync" | "genau.academy Sync" |
| Display name (short) | "Language Skill Up" | "genau.academy" |
| Notetype | "LL Language Stories" | "genau.academy" |
| GUID prefix | "lls-" | "ga-" |
| GUID scope (global) | "lls-glossary" | "ga-glossary" |
| GUID scope (set) | "lls-set:<id>" | "ga-set:<id>" |
| Tag prefix | "lls_" | "ga_" |
| Media file | "lls_<id>.mp3" | "ga_<id>.mp3" |
| Header | "X-LLS-Addon-Version" | "X-GA-Addon-Version" |
| Preview caller | "lls-sync-preview" | "ga-sync-preview" |
| Temp file | "lls-preview.mp3" | "ga-preview.mp3" |
| Deck prefix | "Language Skill Up::" | "genau.academy::" |
| Default deck | "Language Skill Up" | "genau.academy" |
| Package name | "language_skill_up_sync" | "genau_academy_sync" |
| Build output | "language-skill-up-sync.ankiaddon" | "genau-academy-sync.ankiaddon" |

## Migration strategy decisions

1. **GUID migration**: During sync, when pulling data from the server, the
   add-on detects notes with old `lls-` GUIDs (found by `lls_<id>` tag) and
   updates them to `ga-` GUIDs computed with the new scope. The note is found
   by tag, not by GUID, so the scope doesn't need to be reverse-engineered.

2. **Tag migration**: Tags `lls_<id>` are renamed to `ga_<id>` in place.

3. **Deck migration**: Decks with prefix "Language Skill Up::" are renamed
   to "genau.academy::" using Anki's deck rename API. Hierarchical structure
   is preserved.

4. **Notetype migration**: The notetype "LL Language Stories" is renamed to
   "genau.academy" in place (same MODEL_ID `1700000000001`). Field ords,
   templates, and all notes keep their content.

5. **Media migration**: Media files `lls_<id>.mp3` are renamed to `ga_<id>.mp3`
   and the Audio field in notes is updated from `[sound:lls_<id>.mp3]` to
   `[sound:ga_<id>.mp3]`.

6. **Migration timing**: Runs automatically at the start of `sync_all()`,
   before pulling new data. Idempotent — safe to run multiple times.

7. **Backward compatibility**: The new add-on's note lookup checks both
   `ga_<id>` and `lls_<id>` tags, so it works even if migration is partial.

## Ordered tasks

### Task 1 — Display names in source files

- **Files**:
  - Modify `sync.py` (line 1: docstring, line 44: `MODEL_NAME`)
  - Modify `dialog.py` (line 1: docstring, line 63: config path, line 127: window title, line 213: config path)
  - Modify `__init__.py` (line 1: docstring, line 31: `MENU_LABEL`, line 32: `PROGRESS_LABEL`, line 134: window title)
  - Modify `manifest.json` (line 3: `name`)
- **What changes**: Replace all user-visible display strings with the new
  "genau.academy" branding. Exact replacements:
  - `"Language Skill Up Sync"` → `"genau.academy Sync"`
  - `"Language Skill Up"` → `"genau.academy"` (in UI contexts)
  - `"LL Language Stories"` → `"genau.academy"` (MODEL_NAME)
- **Verify**: `python3 -m pytest tests -v` (tests may fail — will be fixed in
  later tasks). `python3 -c "import sync; import dialog; import __init__"` succeeds.
- **Commit**: "Rename display names to genau.academy"

### Task 2 — Code identifiers in sync.py

- **Files**:
  - Modify `sync.py`:
    - Line 75: `scope = "lls-glossary"` → `"ga-glossary"`, `"lls-set:"` → `"ga-set:"`
    - Line 77: `"lls-"` → `"ga-"`
    - Lines 413, 439, 470, 553, 609: `"X-LLS-Addon-Version"` → `"X-GA-Addon-Version"`
    - Lines 833, 911: `"lls_%s"` → `"ga_%s"` (tag)
    - Lines 918, 985, 1028: `"lls_%s.mp3"` → `"ga_%s.mp3"` (media file)
    - Lines 879, 964, 1270: `"Language Skill Up"` → `"genau.academy"` (default deck)
    - Line 1015: `"tag:lls_%s"` → `"tag:ga_%s"`
    - Lines 264, 266-267, 299: docstring references to deck prefix
    - Line 673: docstring reference to notetype
    - Line 805: docstring reference to deck naming
- **What changes**: Replace all internal code identifiers. The GUID formula
  changes from `"lls-" + hash` to `"ga-" + hash` with new scope strings.
- **Verify**: `python3 -m pytest tests -v` (expected to fail — tests not yet updated).
- **Commit**: "Update code identifiers to ga- prefix in sync.py"

### Task 3 — Code identifiers in dialog.py and __init__.py

- **Files**:
  - Modify `dialog.py`:
    - Line 49: `PREVIEW_CALLER = "lls-sync-preview"` → `"ga-sync-preview"`
    - Line 306: `namedtmp("lls-preview.mp3")` → `namedtmp("ga-preview.mp3")`
  - Modify `__init__.py`: (no code identifier changes beyond display names from Task 1)
- **What changes**: Replace internal identifiers in the dialog.
- **Verify**: `python3 -m pytest tests -v` (expected to fail).
- **Commit**: "Update code identifiers in dialog.py"

### Task 4 — Package & build configuration

- **Files**:
  - Modify `manifest.json` (line 2: `"package": "language_skill_up_sync"` → `"genau_academy_sync"`)
  - Modify `build.sh`:
    - Line 1: comment reference
    - Line 11: `out="dist/language-skill-up-sync.ankiaddon"` → `"dist/genau-academy-sync.ankiaddon"`
  - Modify `.github/workflows/ci.yml`:
    - Line 33: `name: language-skill-up-sync.ankiaddon` → `name: genau-academy-sync.ankiaddon`
    - Line 34: `path: dist/language-skill-up-sync.ankiaddon` → `path: dist/genau-academy-sync.ankiaddon`
    - Line 52: `asset="dist/language-skill-up-sync.ankiaddon"` → `asset="dist/genau-academy-sync.ankiaddon"`
    - Line 56: `--title "Language Skill Up Sync ${version}"` → `--title "genau.academy Sync ${version}"`
- **What changes**: Update package name, build output filename, and CI references.
- **Verify**: `bash build.sh` produces `dist/genau-academy-sync.ankiaddon`.
- **Commit**: "Update package name and build configuration"

### Task 5 — Migration: notetype rename

- **Files**:
  - Modify `sync.py`: Add new function `migrate_notetype(col)` after `ensure_model`
    (around line 680)
  - Modify `sync.py`: Call `migrate_notetype(col)` at the start of `sync_all()`
    (around line 887)
- **What changes**:
  - New function `migrate_notetype(col)`:
    ```python
    def migrate_notetype(col):
        """Rename the notetype from 'LL Language Stories' to 'genau.academy'
        in place (same MODEL_ID). Idempotent."""
        old_name = "LL Language Stories"
        new_name = "genau.academy"
        model = col.models.by_name(old_name)
        if model and model["name"] != new_name:
            model["name"] = new_name
            col.models.save(model)
    ```
  - Called at the start of `sync_all()` before any pulling.
- **Verify**: Write test in `tests/test_sync.py` that creates a fake collection
  with old notetype, calls `migrate_notetype`, asserts it's renamed.
- **Commit**: "Add notetype migration to genau.academy"

### Task 6 — Migration: deck rename

- **Files**:
  - Modify `sync.py`: Add new function `migrate_decks(col)` after `migrate_notetype`
  - Modify `sync.py`: Call `migrate_decks(col)` at the start of `sync_all()`
- **What changes**:
  - New function `migrate_decks(col)`:
    ```python
    def migrate_decks(col):
        """Rename decks from 'Language Skill Up::' prefix to 'genau.academy::'.
        Idempotent."""
        old_prefix = "Language Skill Up::"
        new_prefix = "genau.academy::"
        for deck_name in col.decks.names():
            if deck_name.startswith(old_prefix):
                new_name = new_prefix + deck_name[len(old_prefix):]
                col.decks.rename(deck_name, new_name)
    ```
  - Called at the start of `sync_all()` after `migrate_notetype`.
- **Verify**: Write test that creates fake decks with old prefix, calls
  `migrate_decks`, asserts they're renamed.
- **Commit**: "Add deck migration to genau.academy prefix"

### Task 7 — Migration: GUID, tag, and media rename

- **Files**:
  - Modify `sync.py`: Add new function `migrate_notes_and_media(col)` after `migrate_decks`
  - Modify `sync.py`: Call `migrate_notes_and_media(col)` at the start of `sync_all()`
- **What changes**:
  - New function `migrate_notes_and_media(col)`:
    ```python
    def migrate_notes_and_media(col):
        """Migrate notes from old format (lls- GUIDs, lls_ tags, lls_*.mp3 media)
        to new format (ga- GUIDs, ga_ tags, ga_*.mp3 media). Idempotent.

        Strategy: find notes by old tag, update their GUID, tags, and Audio field.
        Rename media files."""
        # Find all notes with old tags
        old_tag_notes = col.find_notes("tag:lls_*")
        for nid in old_tag_notes:
            note = col.get_note(nid)
            # Extract entry id from tag
            old_tag = next((t for t in note.tags if t.startswith("lls_")), None)
            if not old_tag:
                continue
            entry_id = old_tag[4:]  # strip "lls_"
            
            # Compute new GUID — we need the word and scope
            # For now, we can't recompute without scope info, so we'll handle
            # this during the actual sync when we have the payload.
            # Instead, just update the tag here.
            note.tags = [t.replace("lls_", "ga_", 1) if t.startswith("lls_") else t for t in note.tags]
            
            # Update Audio field if it references old media
            if "Audio" in note and note["Audio"]:
                note["Audio"] = note["Audio"].replace("lls_", "ga_")
            
            col.update_note(note)
        
        # Rename media files
        for filename in col.media.files():
            if filename.startswith("lls_") and filename.endswith(".mp3"):
                new_filename = "ga_" + filename[4:]
                data = col.media.read_data(filename)
                col.media.write_data(new_filename, data)
                # Note: we don't delete the old file per "nothing is ever deleted" rule
    ```
  - **Important**: GUID migration is handled during the actual sync (Task 8),
    not here, because we need the server payload to recompute GUIDs correctly.
- **Verify**: Write test that creates fake notes with old tags and media,
  calls `migrate_notes_and_media`, asserts tags and Audio fields are updated.
- **Commit**: "Add tag and media migration"

### Task 8 — GUID migration during sync

- **Files**:
  - Modify `sync.py`: Modify `sync_collection` or the note-writing logic to
    detect and update old GUIDs
  - Modify `sync.py`: Modify note lookup to check both old and new tags
- **What changes**:
  - When writing a note, before checking for existing notes by GUID, also
    check by old tag (`lls_<id>`):
    ```python
    # In the note-writing logic, when looking for existing notes:
    note_ids = col.find_notes(f"tag:ga_{entry_id}") or col.find_notes(f"tag:lls_{entry_id}")
    ```
  - When updating an existing note found by old tag, also update its GUID
    to the new format:
    ```python
    new_guid = note_guid(word, set_id)  # now uses "ga-" prefix
    if note.guid != new_guid:
        note.guid = new_guid
    ```
- **Verify**: Write test that simulates a note with old GUID and old tag,
  runs sync, asserts the note is updated with new GUID and tag.
- **Commit**: "Migrate GUIDs during sync"

### Task 9 — Update tests

- **Files**:
  - Modify `tests/test_sync.py`: Update all 127+ references to old identifiers:
    - `"LL Language Stories"` → `"genau.academy"`
    - `"Language Skill Up::"` → `"genau.academy::"`
    - `"lls-"` → `"ga-"` (in GUID assertions)
    - `"lls_"` → `"ga_"` (in tag assertions)
    - `"lls_<id>.mp3"` → `"ga_<id>.mp3"` (in media assertions)
    - `"X-LLS-Addon-Version"` → `"X-GA-Addon-Version"`
    - `"language_skill_up_sync"` → `"genau_academy_sync"`
    - `"language-skill-up-sync.ankiaddon"` → `"genau-academy-sync.ankiaddon"`
    - GUID hash assertions: update the scope strings in the expected hash computation
  - Modify `tools/anki-addon-check/sync_check.py`: Update all 26+ references
- **What changes**: Replace all old identifiers in tests with new ones.
  The GUID hash assertions need the scope changed from `"lls-glossary"` to
  `"ga-glossary"` etc.
- **Verify**: `python3 -m pytest tests -v` — all tests pass.
- **Commit**: "Update tests for genau.academy rename"

### Task 10 — Bump human_version in manifest.json

- **Files**:
  - Modify `manifest.json` (line 7: `"human_version": "1.4.0"` → next version, e.g. `"1.5.0"`)
- **What changes**: Bump the `human_version` to trigger the 426 upgrade gate
  on the server. The server will reject old add-on versions, forcing users
  to upgrade. **User approved this bump.**
- **Verify**: Manual review. The version should be a minor bump (e.g. 1.4.0 → 1.5.0).
- **Commit**: "Bump human_version to trigger upgrade gate"

### Task 11 — Update README.md

- **Files**:
  - Modify `README.md`: Update all references to "Language Skill Up" → "genau.academy"
- **What changes**: Update documentation strings.
- **Verify**: Manual review.
- **Commit**: "Update README for genau.academy rename"

## What this could break

- **Note-shape parity with the app**: The `.apkg` export in llm-language-stories
  must be updated in lockstep. If the server still sends old deck names or
  expects old GUIDs, sync will break. **Mitigation**: Companion change in the
  server repo must ship first or simultaneously.
- **Existing user data**: If migration fails partway, users could have mixed
  old/new format data. **Mitigation**: Migration is idempotent and the new
  add-on can read both formats during transition.
- **GUID recomputation**: The GUID is content-based and includes the scope.
  If we can't determine the scope for an existing note, we can't recompute
  its GUID. **Mitigation**: We find notes by tag (which contains the entry ID)
  and recompute GUIDs during sync when we have the full payload.
- **Media file rename**: Anki's media API may not support direct rename.
  **Mitigation**: We read, write new, and leave old files (per "nothing is
  ever deleted" rule). Old media files become orphaned but harmless.
- **CI/release pipeline**: The release workflow references the old filename.
  **Mitigation**: Updated in Task 4.

## Verification plan (what validate-change will run)

1. `python3 -m pytest tests -v` — all unit tests pass with new identifiers.
2. `python3 -m unittest discover -s tests` — stdlib path also works.
3. `bash build.sh` — produces `dist/genau-academy-sync.ankiaddon`.
4. `tools/anki-addon-check/.venv/bin/python tools/anki-addon-check/sync_check.py`
   — real-Anki regression check passes.
5. Manual test: Install old add-on, sync some data, install new add-on, sync
   again — verify migration works and no data is lost.
6. Spec AC1–AC7 walked one by one against test names.

## Decisions (resolved with user)

1. **config.json serverUrl**: Stays the same for now — will be changed later.
2. **Server deployment order**: Server and add-on changes ship **simultaneously**.
3. **human_version bump**: **Approved** — bump to trigger the 426 upgrade gate (Task 10).
4. **.apkg-imported notes**: **Approved** — migrate them as well. They will be
   found by content/word matching during sync and updated to the new format.

## Self-interrogation

- **Riskiest step**: Task 7-8 (GUID/tag/media migration). The GUID is
  content-based and we can't reverse-engineer the scope. Made smaller by
  handling GUID updates during sync (Task 8) when we have the full payload,
  and by finding notes by tag rather than GUID.
- **Deliberate non-choices**: 
  - No deletion of old media files (per "nothing is ever deleted" rule)
  - No immediate GUID migration for notes not in the current sync payload
    (they'll be migrated when they next appear in a sync)
  - No new dependencies or config keys
- **Independent verifiability**: Each task (display names, identifiers,
  package, migrations, tests) can be reviewed and rejected independently.
- **Spec coverage**: AC1 → Task 1; AC2 → Tasks 2-3, 8; AC3 → Tasks 5-8;
  AC4 → Task 2; AC5 → Task 4; AC6 → Task 4; AC7 → Task 9.
  Version bump → Task 10.
- **Stranger test**: All identifier mappings are listed in a table, migration
  strategy is decided, and each task names exact files and line numbers.
