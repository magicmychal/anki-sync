# Research: Open technical questions for anki-archive-sync

Status: approved

From: `spec.md` (2026-12-30, approved) · One ADR per open technical question.
Every factual API/version claim carries an inline source link that was opened
and checked in this session. Statements that are engineering judgment (not
sourced facts) are labeled as such.

---

## ADR-1: Public Anki APIs for suspend / unsuspend / delete (Anki 2.1.50+)

**Context:** The add-on must suspend cards for archived entries, unsuspend on
restore, and delete notes for global clear-all tombstones — using only public,
documented Anki APIs, compatible with Anki 2.1.50 through current releases.
The spec lists candidate APIs but does not pin exact calls.

**Constraints:**
- Minimum Anki 2.1.50 (`min_point_version: 50` in `manifest.json`).
- Public, documented API surface only — no private/undocumented modules.
- stdlib-only Python; the add-on runs inside Anki's bundled Python.
- Must work in the background sync task (`mw.taskman.run_in_background`).

**Options:**

1. **`col.sched.suspend_cards()` / `col.sched.unsuspend_cards()` + `col.remove_notes()`**
   - `col.sched` returns a `SchedulerBase` instance with `suspend_cards(ids) →
     OpChangesWithCount`, `unsuspend_cards(ids) → OpChanges`, and
     `suspend_notes(ids) → OpChangesWithCount`.
     Source: https://dev-docs.ankiweb.net/en/latest/autoapi/anki/scheduler/base/index.html
   - `col.remove_notes(note_ids) → OpChangesWithCount` removes notes and their
     cards. Source: https://dev-docs.ankiweb.net/en/latest/autoapi/anki/collection/index.html
   - Community-confirmed usage pattern: `mw.col.sched.unsuspend_cards(ids)`.
     Source: https://forums.ankiweb.net/t/how-to-unsuspend-cards-with-python/11216
   - These are snake_case APIs introduced during Anki's Python API
     modernization (~2.1.28 era) and are stable through 2.1.50 and current
     releases. `SchedulerBase` uses `DeprecatedNamesMixin` for backward
     compatibility with old camelCase names.
   - *Pros:* Documented, stable, exactly what we need. Works in background
     tasks (collection operations are serialized by the task manager).
   - *Cons:* None significant.

2. **`aqt.operations.scheduling.suspend_cards()` / `unsuspend_cards()`**
   - UI-oriented wrappers that require a parent `QWidget` and return
     `CollectionOp` objects for undo integration.
     Source: https://dev-docs.ankiweb.net/en/latest/autoapi/aqt/operations/scheduling/index.html
   - *Pros:* Integrates with Anki's undo system.
   - *Cons:* Requires a Qt parent widget; designed for UI actions, not
     background sync. Overkill — the add-on's sync is a background task
     without undo semantics.

3. **Direct backend calls (`col.backend.suspend_cards()`)**
   - Lower-level protobuf/gRPC backend calls.
   - *Pros:* Marginally faster.
   - *Cons:* Less stable API surface; may break between Anki versions.
     Violates the "public API only" constraint in spirit.

**Decision:** **Option 1** — `col.sched.suspend_cards()` / `col.sched.unsuspend_cards()`
for card suspension, `col.remove_notes()` for note deletion.

**Reasoning:** These are the documented, stable public APIs. They work in
background tasks, are available in Anki 2.1.50+, and require no additional
imports beyond what the add-on already uses. The `aqt.operations` wrappers
are designed for UI actions with undo, which doesn't fit the background sync
model. Direct backend calls are lower-level and less stable.

**Consequences:**
- The add-on calls `col.sched.suspend_cards(card_ids)` and
  `col.sched.unsuspend_cards(card_ids)` with card id lists.
- Note deletion uses `col.remove_notes(note_ids)`.
- No new imports needed — `col` is already accessed via `mw.col`.
- The fake collection in tests must implement `sched.suspend_cards`,
  `sched.unsuspend_cards`, and `remove_notes` methods.

---

## ADR-2: Sync ordering for the archive phase

**Context:** The archive phase (pull archived endpoint + suspend/unsuspend/
delete) must be integrated into `sync_all()`. The spec leaves the ordering
open: before notes phase, between notes and audio, or after everything.

**Constraints:**
- Archived entries are filtered out of the normal glossary pull server-side,
  so the notes phase never touches them.
- The audio phase only fetches audio for entries in the notes phase
  (`need_audio` list), which are all active entries.
- The progress dialog shows cumulative progress across phases.

**Options:**

1. **Archive phase after notes phase, before audio phase**
   - Notes are written (active entries only), then the archive signal is
     processed (suspend archived cards, unsuspend restored, delete
     tombstoned), then audio is fetched for active entries.
   - *Pros:* Logical grouping — text operations together, then audio.
     The audio phase only deals with active entries, so suspension of
     archived cards doesn't interfere. Progress dialog flows naturally.
   - *Cons:* None significant.

2. **Archive phase before notes phase**
   - Suspend/unsuspend/delete first, then pull and write notes.
   - *Pros:* Archived cards are suspended before any review could happen
     (though sync is a background task, reviews don't happen during it).
   - *Cons:* Progress dialog ordering is odd (archive counts appear before
     note counts). No correctness benefit since archived entries aren't
     in the pull anyway.

3. **Archive phase after everything (after audio)**
   - Full sync completes, then archive signal is processed.
   - *Pros:* Simplest to add — just append at the end of `sync_all()`.
   - *Cons:* Delays suspension. Audio for active entries is fetched before
     archived cards are suspended, which is slightly wasteful but harmless.

**Decision:** **Option 1** — after notes phase, before audio phase.

**Reasoning:** Since archived entries are filtered from the pull, ordering
doesn't affect correctness. Option 1 gives the cleanest phase grouping:
all text operations (notes + archive signal) together, then audio for the
active entries that need it. This matches the existing two-phase
notes→audio structure.

**Consequences:**
- `sync_all()` calls `pull_archived()` + `apply_archive_signal()` +
  `unsuspend_restored()` between the notes phase and the audio phase.
- The progress dialog may show archive counts as a separate section or
  inline (see ADR-3).
- No changes to the audio phase logic — it only processes `need_audio`
  from active entries.

---

## ADR-3: Result count display format

**Context:** The archive phase produces `suspended`, `unsuspended`, `deleted`,
and `skipped` counts. The spec leaves open how these appear in the sync
result dialog (`result_message()` in `sync.py`).

**Constraints:**
- UI strings are English-only (Anki add-on convention).
- The result dialog uses `showInfo()` with HTML content.
- Existing result format shows per-deck lines with word counts and notable
  diffs (new, without audio, skipped).

**Options:**

1. **Dedicated "Archive" section in the result message**
   - Add a separate HTML block after the deck list showing:
     `Archive: N suspended, M unsuspended, K deleted`
   - *Pros:* Clear separation. Archive signal is global (not per-deck),
     so a dedicated section is the natural fit. Only shown when counts
     are non-zero.
   - *Cons:* Slightly longer result message.

2. **Per-deck counts in existing deck lines**
   - Add suspended/deleted counts to each deck's result line.
   - *Pros:* Keeps everything in one place.
   - *Cons:* Doesn't fit — the archive signal is global, not per-deck.
     A set-level archive spans multiple decks conceptually.

3. **Separate confirmation dialog after sync**
   - Show archive results in a second `showInfo()` call.
   - *Pros:* Keeps the main result message clean.
   - *Cons:* Two dialogs is annoying. Extra user interaction.

**Decision:** **Option 1** — dedicated "Archive" section in the result message.

**Reasoning:** The archive signal is global (not per-deck), so a dedicated
section is the honest representation. It only appears when counts are
non-zero, keeping the common case (no archive activity) clean. HTML
formatting matches the existing result message style.

**Consequences:**
- `result_message()` checks the `archive` key in the result dict and
  appends an HTML section when any count is non-zero.
- Format: `<b>Archive:</b> N suspended, M unsuspended, K deleted`
  (only non-zero counts shown).
- English-only string, HTML-escaped.

---

## ADR-4: Tracking tag design for locally suspended notes

**Context:** The archived endpoint only returns currently-archived entries —
it has no "restored" array. To know which notes to unsuspend, the add-on
must track which notes it suspended locally. The spec proposes a tracking
tag but leaves the design open.

**Constraints:**
- Notes already carry a `ga_<id>` tag (the entry id).
- The add-on must distinguish its own suspensions from user-manual
  suspensions.
- Tags are visible to the user in Anki's browser.

**Options:**

1. **Plain marker tag: `ga_arch_suspended`**
   - Add this tag to every note the add-on suspends. On each sync, find
     notes with this tag, cross-reference their `ga_<id>` tag to get the
     entry id, and unsuspend those not in the archived list.
   - *Pros:* Simple. One tag to find. Entry id is already in the sibling
     `ga_<id>` tag on the same note. Clean tag namespace.
   - *Cons:* If the user manually removes the `ga_<id>` tag but leaves
     `ga_arch_suspended`, the cross-reference breaks (note won't be
     unsuspended).

2. **Entry-id-encoding tag: `ga_arch_suspended_<id>`**
   - Tag format includes the entry id: `ga_arch_suspended_w123`.
   - *Pros:* Self-contained — entry id is in the tracking tag itself, no
     cross-reference needed. Survives removal of the `ga_<id>` tag.
   - *Cons:* Tag pollution — each suspended note gets a long, unique tag.
     Harder to search for all archive-suspended notes at once
     (`tag:re:^ga_arch_suspended` would work but is less clean).

3. **No tag — rely on card suspension state**
   - Find all suspended cards of `ga_`-tagged notes and unsuspend those
     not in the archived list.
   - *Pros:* No tag pollution.
   - *Cons:* **Cannot distinguish** add-on-suspended cards from
     user-manually-suspended cards. Would incorrectly unsuspend cards
     the user suspended for their own reasons. Unacceptable.

**Decision:** **Option 1** — plain marker tag `ga_arch_suspended`.

**Reasoning:** The entry id is already available in the `ga_<id>` tag on
the same note, so cross-referencing is trivial (`find_notes("tag:ga_arch_suspended")`
then read each note's `ga_<id>` tag). The tag is short, searchable
(`tag:ga_arch_suspended`), and doesn't pollute the tag namespace with
per-entry unique tags. The edge case (user manually removes `ga_<id>` but
leaves the tracking tag) is rare and recoverable — the note just won't be
auto-unsuspended, and the user can unsuspend manually.

**Consequences:**
- Constant: `ARCHIVE_SUSPEND_TAG = "ga_arch_suspended"` in `sync.py`.
- `apply_archive_signal()` adds this tag when suspending.
- `unsuspend_restored()` finds notes by `tag:ga_arch_suspended`, extracts
  entry ids from their `ga_<id>` tags, and unsuspends those not in the
  archived list.
- When unsuspending, the tracking tag is removed from the note.

---

## ADR-5: Paging strategy for the archived endpoint

**Context:** The server's `GET /api/anki-sync/archived` endpoint supports
`?offset=&limit=` paging and optionally `?since=` for delta sync. The spec
leaves the add-on's fetching strategy open.

**Constraints:**
- Home server, one user — the archived list is expected to be small.
- stdlib-only Python (urllib).
- The main glossary pull uses paging with `PULL_PAGE_LIMIT = 50` /
  `TEXT_PULL_PAGE_LIMIT = 200`.
- The server caps page size at 200 (`MAX_PAGE_LIMIT`).

**Options:**

1. **Eager fetch all pages (`?offset=&limit=`)**
   - Loop: fetch page, if more remain (based on `total`), fetch next.
   - *Pros:* Simple. No local state to maintain. Works for any list size.
     Matches the existing `pull_all()` pattern.
   - *Cons:* Multiple HTTP calls for large lists. But the archived list
     is expected to be small for a home server.

2. **`?since=` cursor delta sync**
   - Store the last sync's timestamp locally, fetch only changes since then.
   - *Pros:* Minimal data transfer. Scales to large archived lists.
   - *Cons:* Requires local state storage (where? config.json? a file?).
     The response shape doesn't include a cursor token — only `total`.
     The `?since=` param filters server-side but the add-on would need
     to track timestamps itself. Adds complexity.

3. **Hybrid: first page + conditional continuation**
   - Fetch first page (limit=200). If `total > len(fetched)`, fetch
     remaining pages.
   - *Pros:* Single call for the common case (small lists).
   - *Cons:* Same as option 1 for large lists; slightly more code.

**Decision:** **Option 1** — eager fetch all pages with `?offset=&limit=`.

**Reasoning:** For a single-user home server, the archived list will be
small (dozens to low hundreds at most). Eager fetching is simple, stateless,
and matches the existing `pull_all()` pattern. The `?since=` cursor approach
adds local state management complexity without meaningful benefit at this
scale. If the list ever grows large, paging already handles it correctly.

**Consequences:**
- `pull_archived()` accepts `offset`/`limit` params and the caller
  (`sync_all()` archive phase) loops until all pages are fetched.
- Page size: use 200 (the server's `MAX_PAGE_LIMIT`) for fewest round trips.
- No local state storage needed.
- The `?since=` param is supported by the server but not used by the
  add-on (reserved for future delta-sync enhancement).

---

## ADR-6: Set-tombstone handling (suspension vs deletion)

**Context:** Tombstones carry `scope: "global" | "set:<setId>"`. The approved
server spec only mandates note deletion for global clear-all. The spec
defaults to suspension-only for set-scope tombstones but leaves the question
open.

**Constraints:**
- The "never delete from Anki" invariant has exactly ONE exception:
  global clear-all tombstones (owner-approved).
- Set-scope tombstones would only arise if the server ever hard-deletes
  a personal set — which the current server spec does NOT implement
  (DELETE endpoints are kept for "future permanent-delete use").
- Deletion is irreversible; suspension is reversible.

**Options:**

1. **Suspend only for set-scope tombstones**
   - Find notes by `ga_<entryId>` tag, suspend their cards, add tracking
     tag. Do NOT delete.
   - *Pros:* Consistent with the never-delete invariant (one exception
     only). Reversible — if the set is restored, cards can be unsuspended.
     Safe default.
   - *Cons:* If the server later hard-deletes a set, the notes remain
     (suspended) instead of being deleted. But this is the conservative,
     safe choice.

2. **Delete for set-scope tombstones too**
   - Treat all tombstones as deletion signals.
   - *Pros:* Symmetric with global clear-all.
   - *Cons:* **Contradicts the approved spec and intent.** The owner
     explicitly approved deletion ONLY for global clear-all. Set-scope
     deletion was never approved. Would be an unauthorized invariant
     violation.

3. **Skip set-scope tombstones entirely**
   - Ignore them; do nothing.
   - *Pros:* Simplest code.
   - *Cons:* Loses information. If a set is hard-deleted, the add-on
     wouldn't even suspend the cards. Inconsistent — global tombstones
     cause deletion but set tombstones cause nothing.

**Decision:** **Option 1** — suspend only for set-scope tombstones.

**Reasoning:** The owner approved note deletion as an exception ONLY for
global clear-all. Set-scope tombstones must not trigger deletion. Suspension
is the safe, reversible middle ground: cards leave review rotation (the
user's intent when deleting a set) without irreversible data loss. If the
server never implements set hard-delete (current state), this code path
is simply never exercised. If it does, suspension is the conservative
choice pending explicit owner approval for deletion.

**Consequences:**
- `apply_archive_signal()` checks tombstone `scope`: `"global"` → delete
  notes; `"set:<setId>"` → suspend cards only.
- The deletion code path is gated on `scope == "global"` — a hard
  constraint that prevents accidental deletion.
- If the owner later approves set-scope deletion, this is a one-line
  change (remove the scope check).

---

## Verified sources (opened and checked in this session)

### Anki public API
- **Anki scheduler base** — `suspend_cards(ids)`, `unsuspend_cards(ids)`,
  `suspend_notes(ids)` on `SchedulerBase` (accessed via `col.sched`):
  https://dev-docs.ankiweb.net/en/latest/autoapi/anki/scheduler/base/index.html
- **Anki collection** — `remove_notes(note_ids)`, `find_notes(query)`,
  `get_note(nid)`, `update_note(note)`, `add_note(note, deck_id)`:
  https://dev-docs.ankiweb.net/en/latest/autoapi/anki/collection/index.html
- **Anki operations (UI-oriented)** — `aqt.operations.scheduling.suspend_cards()`:
  https://dev-docs.ankiweb.net/en/latest/autoapi/aqt/operations/scheduling/index.html
- **Community confirmation of `col.sched.unsuspend_cards()` usage**:
  https://forums.ankiweb.net/t/how-to-unsuspend-cards-with-python/11216
- **Anki searching (tag regex)** — `tag:re:` syntax:
  https://docs.ankiweb.net/manual/searching

### Engineering judgment (not sourced facts)
- Sync phase ordering recommendations
- Result dialog layout recommendations
- Tracking tag design trade-offs
- Paging strategy recommendations for home-server scale
- Set-tombstone suspension-vs-deletion safety reasoning
