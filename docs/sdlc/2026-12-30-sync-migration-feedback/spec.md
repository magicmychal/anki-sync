# Spec: Migration progress, deck fallback, and archived-note summary

From: `intent.md` (2026-12-30, approved) · Status: approved

## Acceptance criteria

Each criterion is independently checkable; validate-change walks this list
with Pass/Fail and evidence.

- AC1 — **Given** old-format data exists in the collection (legacy deck,
  notetype, tags, or media), **When** a sync starts, **Then** the progress UI
  shows **Migration in progress…** before migration work begins and keeps that
  label until migration completes; there is no unlabeled blank interval.
- AC2 — **Given** no old-format data exists, **When** a sync starts, **Then**
  no migration-in-progress label is shown and the existing notes/audio
  progress flow is unchanged.
- AC3 — **Given** an old deck can be renamed or merged, **When** migration
  runs, **Then** it becomes the corresponding `genau.academy::` deck, its
  notes/cards/media are preserved, and no duplicate old set remains.
- AC4 — **Given** renaming or merging the old deck cannot be completed, **When**
  the approved fallback runs, **Then** only that old deck, its descendant
  decks, and their cards/orphaned notes may be removed; the target/new deck
  and unrelated decks/notes/cards/media are preserved. The owner explicitly
  confirmed that deleting the old set's contents is allowed. This is the
  owner-approved exception to the never-delete rule.
- AC5 — **Given** a migration error occurs outside deck rename/merge fallback,
  **When** the sync handles it, **Then** the error is surfaced and the fallback
  does not delete any deck or data.
- AC6 — **Given** the archive phase archives one or more unique notes, **When**
  the sync summary is shown, **Then** it includes **N notes archived**, where
  N counts unique notes rather than cards, alongside the existing suspended,
  unsuspended, and deleted labels.
- AC7 — **Given** an archived note has multiple cards, **When** the summary is
  generated, **Then** that note contributes exactly one to **N notes archived**.
- AC8 — **Given** an older result object has no archived-count field, **When**
  `result_message()` renders it, **Then** existing output remains compatible
  and no new count is invented.

## Technical requirements

Mapped to exact existing files in the add-on repo.

### Legacy detection and progress — `sync.py`, `__init__.py`, `tests/test_sync.py`

- Add a read-only legacy-data detector in `sync.py` that checks the existing
  legacy notetype, `Language Skill Up::` deck prefix, `lls_` note tags, and
  `lls_*.mp3` media without modifying the collection. Use `media.dir()` with
  Python stdlib directory listing for media detection; do not rely on
  `media.files()` or `media.read_data()`, which are not available in Anki
  2.1.50. If media migration remains in scope, read old files through
  `media.dir()` with stdlib file I/O and write replacements with
  `media.write_data()`.
- `sync_all()` must run that detector before `migrate_collection()`. When it
  returns true, emit a phase callback labelled **Migration in progress…**
  before migration starts; when false, emit no migration label.
- `__init__.py` must display that callback through the existing progress
  dialog path. No new dialog or configuration API is required unless the
  callback tests demonstrate a rendering gap.
- Tests must cover both detection outcomes and verify that detection itself
  does not mutate the fake collection.

### Deck migration — `sync.py`, `tests/test_sync.py`, `tools/anki-addon-check/sync_check.py`

- `migrate_decks()` must use the public Anki deck API with the actual deck
  object or deck id expected by `col.decks.rename()`; passing a deck-name
  string is not sufficient.
- Rename/merge must target the corresponding `genau.academy::` deck and
  preserve notes, cards, and media. If the target deck already exists, merge
  into it rather than creating a duplicate old set.
- Fallback removal is allowed only after rename and merge both fail. It must
  be limited to the old deck and its descendants and must never remove the
  target/new deck or unrelated data. The owner confirmed that this fallback
  may delete the old deck's cards, descendant decks, and orphaned notes;
  this destructive behavior must be tested and called out in validation.
  Other migration errors must not trigger fallback deletion.
- Extend the fake collection only with the public API surface needed by these
  tests; do not use private Anki modules.
- Add a real-collection regression case for old-deck rename/merge and the
  destructive fallback path in `tools/anki-addon-check/sync_check.py`, following
  research ADR-1.

### Archived-note result — `sync.py`, `tests/test_sync.py`

- Preserve the existing archive result fields and add an explicit unique-note
  archived count for the new summary label. The count must deduplicate note
  ids, not count cards or archived entries blindly.
- `result_message()` must render **N notes archived** when that count is
  non-zero, while retaining the existing suspended, unsuspended, and deleted
  labels. Missing the new field on older result objects must remain safe.
- Tests must cover multiple cards on one note, multiple notes, zero archived
  notes, and an older result object without the new field.

## API changes

- Server endpoints: **none**.
- Anki APIs: existing progress callback and archive scheduler/note APIs remain;
  deck rename/merge/remove calls must use only public, documented APIs compatible
  with Anki 2.1.50+. The sequence is specified by research ADR-1: rename with a
  deck object/id, move cards with `col.set_deck()` for collisions, and use
  narrowly scoped deck removal only for the approved fallback.

## Config changes

- None. No new `config.json` keys or dialog settings.

## Anki specifics

- Minimum Anki version remains `min_point_version: 50` in `manifest.json`.
- Migration remains inside the existing background sync task; progress updates
  must be marshalled to the main thread through the existing task-manager path.
- No private `anki` or `aqt` modules, raw collection SQLite access, or new
  threads are allowed. Existing guarded imports remain so the modules stay
  importable outside Anki, and note-shape parity with the app is unchanged.

## Build and packaging impact

- No `build.sh` changes and no new package files beyond the normal Python
  sources and tests.
- Do not bump `manifest.json` `human_version`; a release requires an explicit
  request. Rebuild the `.ankiaddon` only during the release/validation flow.

## Security considerations

- Bearer tokens are never logged or included in errors; HTTPS enforcement is
  unchanged.
- The old-deck fallback is narrowly scoped to a failed rename/merge of that
  old deck. It must not become a general deletion path.
- No new dependencies, secrets, environment variables, or network endpoints.

## Edge cases

- Legacy detection is read-only and must not trigger migration by itself.
- A target deck with the desired new name already exists: merge into it without
  duplicating notes/cards; never delete the target.
- Rename succeeds but a later unrelated migration fails: do not remove the old
  deck as a fallback for that unrelated error.
- One archived note with several cards contributes one to the archived-note
  count; existing card-suspension behavior is unchanged.
- Fake-collection and real-Anki API differences must be covered by unit tests
  plus the local real-Anki regression check.

## Flagged concerns

- **Owner-approved deletion exception**: removing an old deck after a failed
  rename/merge, including its descendants, cards, and orphaned notes, is an
  explicit exception to the add-on's normal never-delete invariant. It must be
  narrowly scoped, tested, and called out in validation; it must never affect
  the target/new deck or unrelated data.
- **Current deck API risk**: `migrate_decks()` currently passes a deck-name
  string to `col.decks.rename()`. Real-Anki verification is required before
  claiming the old-set migration is fixed.

## Resolved by research

1. **Deck migration:** ADR-1 specifies public deck enumeration and rename with
   a deck object/id, card moves through `col.set_deck()` for target
   collisions, and narrowly scoped fallback removal. The owner confirmed that
   fallback removal may delete the old deck's descendants, cards, and
   orphaned notes.
2. **Legacy detection:** ADR-2 specifies read-only notetype, deck, tag, and
   media probes. Media detection uses `media.dir()` with Python stdlib;
   media migration uses stdlib reads and `media.write_data()` rather than
   the unavailable Anki 2.1.50 `media.files()`/`read_data()` methods.
