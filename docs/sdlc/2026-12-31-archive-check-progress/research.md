# Research: Counter-based sync progress

Status: approved

## ADR-1: Migration counter model

**Context:** The approved spec requires count-based migration progress but
does not define what migration's `total` represents. The constraints are to
preserve migration behavior, use only existing public Anki APIs and the
bundled Python/PyQt stack, add no dependencies, and avoid an unexplained
indeterminate pause. The relevant migration phases are notetype, decks,
notes, and media; repository inspection shows that deck rename/merge can
change the number of legacy decks during migration.

**Options:**

1. **Fixed migration phases — four units: notetype, decks, notes, media.**
   Emit `done` from 0 to 4 as each phase completes. Maintenance/fit/complexity/
   license: internal stdlib/PyQt implementation only; no external component,
   dependency, configuration, or new license is introduced (engineering
   judgment). Anki compatibility: it uses the existing migration code and no
   new Anki API (engineering judgment). The trade-off is coarse progress: one
   phase can contain many items, and the bar does not show item-level work.
2. **Pre-count legacy work items — legacy decks + legacy notes + legacy media
   files.** The public APIs can enumerate the inputs: `DeckManager.all_names_and_ids()`
   returns deck names/IDs, `Collection.find_notes()` returns matching note
   IDs, and `MediaManager.dir()` returns the media directory
   ([decks](https://dev-docs.ankiweb.net/en/latest/autoapi/anki/decks/index.html),
   [collection](https://dev-docs.ankiweb.net/en/latest/autoapi/anki/collection/index.html),
   [media](https://dev-docs.ankiweb.net/en/latest/autoapi/anki/media/index.html)).
   This offers granular counts, but deck merges can rename/remove several
   legacy decks in one operation and media migration can skip an existing
   destination. Mapping those mutations to a stable precomputed total would
   require additional bookkeeping and tests (engineering judgment based on
   the repository's migration code). No external dependency or license is
   added (engineering judgment).
3. **Count legacy decks only.** `all_names_and_ids()` provides a straightforward
   deck total ([source](https://dev-docs.ankiweb.net/en/latest/autoapi/anki/decks/index.html)).
   This is simple and uses an existing public API, but it ignores note and
   media migration and can show completion while those phases still have
   work (engineering judgment).

**Decision:** Recommend **option 1, fixed migration phases**. It satisfies the
counter-based requirement with the smallest behavioral and implementation
risk, requires no pre-scan, and does not invent a misleading item total when
migration mutates the legacy set. This is a recommendation for owner approval,
not a silent spec change.

**Consequences:** Migration progress will be coarse (`0/4` through `4/4`),
with one unit per migration phase. If item-level migration progress is
required instead, the spec must be corrected and option 2 needs a separate
design for deck merges, skipped media, and stable totals. No new dependency,
server API, configuration, or Anki API is introduced.

## Sources opened and checked

- [Anki decks API — `all_names_and_ids()`](https://dev-docs.ankiweb.net/en/latest/autoapi/anki/decks/index.html)
- [Anki collection API — `find_notes()` and `get_note()`](https://dev-docs.ankiweb.net/en/latest/autoapi/anki/collection/index.html)
- [Anki media API — `dir()`](https://dev-docs.ankiweb.net/en/latest/autoapi/anki/media/index.html)
- Repository inspection: `sync.py` (`migrate_collection()`, `migrate_decks()`,
  `migrate_notes_and_media()`), `tests/test_sync.py`, and `AGENTS.md`.
