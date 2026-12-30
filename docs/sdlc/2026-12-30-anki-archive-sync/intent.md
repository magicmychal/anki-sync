# Intent: Companion add-on change for server archive/restore signals

Author: Michal Pawlicki · Date: 2026-12-30 · Status: approved

## Problem

The server (llm-language-stories) has approved a soft-delete / archive
feature for glossary words, set words, and whole sets (see
`docs/sdlc/2026-12-30-anki-archive-signal/` in the server repo). When a word
is archived on the server, the Anki add-on has no way to learn about it —
it only pulls active entries via `GET /api/anki-sync/glossary`. The
corresponding Anki notes keep appearing in reviews forever, even though the
word no longer exists as active on the server.

The add-on's core invariant is "nothing is ever deleted from Anki." This
intent defines the companion add-on change that consumes the server's
archive signal: suspend cards for archived entries, unsuspend on restore,
and — for the one approved exception (global clear-all) — delete notes
via durable tombstones.

## Proposed outcome

After this change, the Anki add-on syncs archive state from the server:

- **Archive signal**: on each sync, the add-on calls
  `GET /api/anki-sync/archived` and suspends the Anki cards of any
  `ga_<id>`-tagged notes whose entries appear in the `words` or `sets`
  arrays. Suspended cards leave review rotation; notes remain in the
  collection.
- **Restore signal**: when an entry is no longer in the archived list
  (because it was restored on the server), the add-on unsuspends its
  cards and they re-enter review rotation.
- **Re-add preserves edits**: when a word is re-added on the server (the
  server restores the archived row by `normalized_key`), the add-on
  unsuspends the cards and continues syncing field updates — archived
  edits are preserved because the server does not overwrite them.
- **Global clear-all exception**: when the server hard-deletes the entire
  global glossary, it writes tombstone records. The add-on deletes the
  corresponding Anki notes (by `ga_<id>` tag) — this is the **single
  explicit exception** to the "never delete from Anki" invariant, approved
  by the owner.
- **Archived notes are not field-updated while archived**: archived notes
  remain in the collection with their cards suspended, but they do NOT
  receive field updates (text, translation, sentence) on re-sync — the
  server filters archived entries out of the normal glossary pull. Field
  updates propagate only after the entry is restored to active on the
  server (at which point the cards are unsuspended and the next normal
  pull updates the fields).
- **Backward compatibility**: against a server without the archived
  endpoint (HTTP 404), the add-on skips the archive phase silently and
  behaves exactly as before.

## Affected parts of the app

Add-on (this repo):

- `sync.py` — new `pull_archived()` HTTP function for
  `GET /api/anki-sync/archived`; new collection functions to suspend /
  unsuspend cards and delete notes by `ga_<id>` tag; integration into
  `sync_all()` (or a new phase) to process the archive signal.
- `__init__.py` — possibly surface suspended/deleted counts in the sync
  result dialog (`result_message()` in `sync.py`).
- `dialog.py` — no changes expected (sync options unchanged).
- `tests/test_sync.py` — new tests for archive signal processing against
  the fake collection.
- `manifest.json` — `human_version` bump only when the user explicitly
  requests a release (per repo rules).

Server (llm-language-stories repo, already approved):

- `GET /api/anki-sync/archived` endpoint returning
  `{sets: [{id, archivedAt}], words: [{id, setId?, archivedAt}], tombstones: [{entryId, scope, deletedAt}], total}`.
- `deletion_tombstones` table with 90-day retention.
- Archive/restore endpoints for global words, set words, and sets.

Systems: Anki public API (`mw.col`, card suspension via scheduler,
note deletion), add-on HTTP client (urllib, stdlib only).

## Constraints

- **Public Anki APIs only** — no private/undocumented `anki` or `aqt`
  modules. Minimum Anki 2.1.50 (`min_point_version: 50`). Card
  suspension/unsuspension and note deletion must use documented public
  APIs.
- **"Never delete from Anki" — one exception**: the add-on never deletes
  notes EXCEPT for global clear-all tombstones (owner-approved exception,
  server intent decision 4). All other archive signals lead to
  *suspension*, not deletion.
- **HTTPS only** — bearer token never logged or exposed; no SSL
  verification bypass.
- **stdlib-only Python** — no new dependencies; the add-on runs with only
  what Anki bundles (Python stdlib + PyQt).
- **Note-shape parity** — model name, field names, guid scheme, and tag
  format (`ga_<id>`, legacy `lls_<id>`) must stay in lockstep with the
  app's `.apkg` export.
- **Backward compatibility** — old servers without `/api/anki-sync/archived`
  (HTTP 404) must be handled gracefully; old add-on versions must keep
  working against the new server (the normal pull route is unchanged).
- **Guard all `aqt`/`anki` imports** — modules stay importable outside
  Anki for pytest.
- **Entry ID sanitization** — server-provided ids from the archived
  endpoint must pass `sanitize_entry_id()` before use in tags, search
  queries, or media filenames (existing F-1/F-2 hardening).

## Out of scope

- We are NOT changing the server-side API or database (already approved
  in the llm-language-stories repo).
- We are NOT adding two-way sync (pushing Anki edits back to the server).
- We are NOT changing the sync options dialog UI.
- We are NOT implementing permanent-delete endpoints (the existing
  DELETE endpoints are kept server-side for future use).
- We are NOT changing the `.apkg` export format.
- We are NOT bumping `human_version` without explicit user request.

## Open questions

- **Sync ordering**: at what point in `sync_all()` does the archive
  signal get processed — before pulling the glossary, after writing
  notes, or as a separate phase?
- **Public API usage**: exact public Anki API calls for suspending cards
  (`col.sched.suspend_cards` vs `anki.scheduler.base.suspend_cards`),
  unsuspending, and deleting notes in Anki 2.1.50+ — which are stable
  across versions?
- **Result counts**: how are suspended / unsuspended / deleted counts
  reported in the sync result dialog? New fields in the per-deck result
  dict, or a separate summary section?
- **Deletion scope for set tombstones**: tombstones carry
  `scope: "global" | "set:<setId>"`. For `set:<setId>` tombstones (if the
  server ever hard-deletes a set), does the add-on delete notes or only
  suspend? The approved server spec only mandates deletion for global
  clear-all.
- **Set-level archive transport**: when a whole set is archived, the
  response includes the set id in `sets` AND all word ids in `words`
  (per ADR-5). Does the add-on suspend by set id (finding all notes in
  the set's deck) or by iterating word ids? Both are available.
- **Tombstone retention edge**: tombstones are retained 90 days with
  lazy cleanup. What should the add-on do if it encounters a tombstone
  for a note that no longer exists in the collection?

## Source

- Conversation with Michal Pawlicki, 2026-12-30.
- Companion to approved server change:
  `/Users/michalpawlicki/Repositories/llm-language-stories/docs/sdlc/2026-12-30-anki-archive-signal/`
  (intent.md, spec.md, research.md — all Status: approved).
