# Research: sync migration feedback and safe collection migration

Author: Michal Pawlicki · Date: 2026-12-30 · Status: draft

## Scope

This research resolves the two open technical questions in the approved
`spec.md`: the public Anki 2.1.50+ deck migration sequence and read-only
legacy-data detection. It does not change application code.

## Verified sources

The following pages and source files were opened and checked during this
research session:

- [Anki 2.1.50 `decks.py`](https://raw.githubusercontent.com/ankitects/anki/2.1.50/pylib/anki/decks.py)
- [Anki 2.1.50 `collection.py`](https://raw.githubusercontent.com/ankitects/anki/2.1.50/pylib/anki/collection.py)
- [Anki 2.1.50 `media.py`](https://raw.githubusercontent.com/ankitects/anki/2.1.50/pylib/anki/media.py)
- [Anki 2.1.50 `models.py`](https://raw.githubusercontent.com/ankitects/anki/2.1.50/pylib/anki/models.py)
- [Anki 2.1.50 deck removal implementation](https://raw.githubusercontent.com/ankitects/anki/2.1.50/rslib/src/decks/remove.rs)
- [Current `anki.decks` API documentation](https://dev-docs.ankiweb.net/en/latest/autoapi/anki/decks/index.html)
- [Anki deck-merging FAQ](https://docs.ankiweb.net/faqs/merging-or-combining-two-decks)
- [Anki search documentation](https://docs.ankiweb.net/manual/searching)
- [Python 3.9 `os` documentation](https://docs.python.org/3.9/library/os.html#os.listdir)
- [Anki 2.1.50 release page](https://github.com/ankitects/anki/releases/tag/2.1.50)

## ADR-1: Rename first, merge by moving cards, and treat fallback removal as destructive

**Context:** The spec requires old `Language Skill Up::` decks to become the
corresponding `genau.academy::` decks, with rename/merge preferred and a
narrowly scoped old-deck fallback. Anki 2.1.50's public `rename()` accepts a
deck object or deck id, not a deck-name string. The official merging FAQ says
that decks are combined by moving cards; it does not describe a separate
merge operation.

**Options:**

1. **Public Anki API rename/merge sequence — recommended.** Maintenance and
   fit: this uses the official Anki project and its existing collection API,
   with no separate package or service; the [2.1.50 release](https://github.com/ankitects/anki/releases/tag/2.1.50)
   and source tag are available. Complexity: moderate because target
   collisions and child decks must be handled explicitly. License: the
   [Anki source](https://raw.githubusercontent.com/ankitects/anki/2.1.50/pylib/anki/decks.py)
   header identifies GNU AGPLv3 or later; calling the API introduces no new
   bundled third-party library. Compatibility: the 2.1.50 source confirms
   `all_names_and_ids()`, `by_name()`, `id_for_name()`, `rename()`, and
   `remove()` in `decks.py`, and `set_deck()` in `collection.py`.
2. **Rename only and leave collisions untouched.** Maintenance, fit,
   complexity, and license are the same as option 1, but it is simpler. It
   does not satisfy the approved requirement to merge when the target deck
   already exists, so it is not sufficient.
3. **Raw SQLite or private backend calls.** This would avoid some API
   adaptation work but is explicitly prohibited by the repository rules and
   the spec. It is rejected regardless of its implementation complexity or
   lack of a new package dependency.

**Decision:** Use option 1. Enumerate decks with `all_names_and_ids()`, resolve
an old deck with `by_name()` or `id_for_name()`, and call
`rename(deck_or_id, new_name)` only when `id_for_name(new_name)` is absent.
When the target exists, find the source cards with `find_cards()` and move
them with `col.set_deck(card_ids=..., deck_id=target_id)`; never remove or
rename the target. Process child decks before their parent and re-enumerate
after renames so a parent removal cannot strand unmerged children. Fallback
removal is permitted only after both rename and merge fail, and only for the
old deck.

**Safety issue requiring owner review:** Anki 2.1.50's
[`remove_decks_and_child_decks()`](https://raw.githubusercontent.com/ankitects/anki/2.1.50/rslib/src/decks/remove.rs)
deletes all cards in a normal deck and its child decks, then removes orphaned
notes. Thus `col.decks.remove([old_id])` is not metadata-only removal. If
AC4 is intended to preserve the old deck's notes/cards/media, the spec must
be corrected and a different fallback is required. If the owner intends the
old set's contents to be deleted as part of the approved fallback, that
semantics must be recorded explicitly before implementation.

**Consequences:** The implementation must not pass a deck-name string to
`rename()`, must not use raw SQL, and must test target collisions and nested
decks. The fallback remains an exception to the normal never-delete rule and
needs a real-collection regression test.

## ADR-2: Detect legacy data with read-only public probes

**Context:** The spec requires a detector for the legacy notetype, deck
prefix, `lls_` note tags, and `lls_*.mp3` media before migration starts. The
detector must not modify the collection or run a migration in order to learn
whether migration is needed.

**Options:**

1. **Public read probes plus standard-library media directory listing —
   recommended.** Maintenance and fit: these are existing Anki APIs plus
   Python stdlib, with no new dependency. Complexity: low; each probe maps to
   one legacy data class. License: no third-party package is introduced; the
   Anki source headers identify AGPLv3 or later. Compatibility: the 2.1.50
   sources confirm `models.by_name()`, `decks.all_names_and_ids()`,
   `collection.find_notes()`, and `media.dir()`; the [search
   documentation](https://docs.ankiweb.net/manual/searching) documents tag
   prefix searches, and the [Python `os` documentation](https://docs.python.org/3.9/library/os.html#os.listdir)
   covers standard-library directory listing.
2. **Use `media.files()` or `media.read_data()` for detection.** This is not a
   viable 2.1.50 option: the checked
   [`media.py`](https://raw.githubusercontent.com/ankitects/anki/2.1.50/pylib/anki/media.py)
   exposes `dir()`, `have()`, `write_data()`, and other methods, but not those
   two methods. The current code's media migration path therefore needs a
   separate compatibility correction.
3. **Run the migrations and infer legacy data from their effects.** This is
   rejected because it is not read-only and defeats the requirement to show
   migration feedback before migration begins. Raw SQLite inspection is also
   rejected by the repository's public-API rule.

**Decision:** Use option 1. Check `col.models.by_name("LL Language Stories")`;
inspect deck names from `col.decks.all_names_and_ids()` for the old prefix;
call `col.find_notes("tag:lls_*")`; and list `col.media.dir()` with Python
stdlib to find `lls_*.mp3` filenames. These probes only read state and do not
invoke a migration or media write.

**Consequences:** The fake collection must implement the same public surface
used by the detector, and the real-Anki regression check must cover media
detection. The plan must replace the current `media.files()`/`read_data()`
assumption with a 2.1.50-compatible stdlib/public-API approach if media
migration remains in scope.

## Spec corrections and owner review

1. **AC4 fallback semantics:** confirm whether removing the old deck may also
   remove its cards, child decks, and orphaned notes. The current wording
   must not be interpreted as metadata-only removal.
2. **Media compatibility:** confirm that the planned media migration may use
   `media.dir()` plus stdlib file reads and `media.write_data()`, rather than
   the unavailable 2.1.50 `media.files()`/`read_data()` methods.

No application code was edited. The next stage is plan-implementation only
after this research and any required spec corrections are approved.
