# Plan: Add-on consumption of server archive/restore signals

Status: approved

From: `spec.md` (2026-12-30, approved) · `research.md` (approved) · `intent.md` (approved)

## Goal

Add an archive phase to the Anki add-on sync that consumes the server's
`GET /api/anki-sync/archived` endpoint: suspend cards for archived entries,
unsuspend on restore, and delete notes only for global clear-all tombstones.

## Global constraints (from spec, verbatim)

- **Public Anki APIs only** — `col.sched.suspend_cards()`,
  `col.sched.unsuspend_cards()`, `col.remove_notes()`. No private modules.
  Minimum Anki 2.1.50 (`min_point_version: 50`).
- **"Never delete from Anki" — one exception**: note deletion ONLY for
  tombstones with `scope == "global"`. Set-scope tombstones → suspend only.
- **HTTPS only** — bearer token never logged or exposed.
- **stdlib-only Python** — no new dependencies.
- **Note-shape parity** — model name, fields, guid scheme, tag format
  (`ga_<id>`, legacy `lls_<id>`) unchanged.
- **Backward compatibility** — old servers (404 on archived endpoint) must
  work; old add-on versions must keep working against the new server.
- **Entry ID sanitization** — all ids from the archived endpoint must pass
  `sanitize_entry_id()` before use.
- **Guard all `aqt`/`anki` imports** — modules stay importable outside Anki.
- **No `human_version` bump** without explicit user request.
- **No config.json changes.**

## Approved ADR decisions (from research.md)

- **ADR-1**: `col.sched.suspend_cards()` / `col.sched.unsuspend_cards()` +
  `col.remove_notes()` — public APIs, stable 2.1.50+.
- **ADR-2**: Archive phase runs after notes phase, before audio phase.
- **ADR-3**: Result counts shown as a dedicated "Archive" HTML section in
  `result_message()`, only when non-zero.
- **ADR-4**: Tracking tag `ga_arch_suspended` (plain marker), cross-referenced
  via the sibling `ga_<id>` tag on the same note.
- **ADR-5**: Eager paging with `?offset=&limit=` (page size 200), no `?since=`
  cursor.
- **ADR-6**: Set-scope tombstones → suspend only, never delete.

## Branch

`anki-archive-sync` — one feature branch for the whole plan.

---

## Task 1: Fake collection suspend/delete support

**Files:**
- `Modify:` `tests/test_sync.py` — `FakeCard` class (~line 118), `FakeCollection` class (~line 207)

**What changes:**
- `FakeCard.__init__` gains `self.suspended = False`
- `FakeCollection` gains a `sched` sub-object (simple namespace) with:
  - `suspend_cards(card_ids)` — set `suspended = True` on matching cards
  - `unsuspend_cards(card_ids)` — set `suspended = False` on matching cards
- `FakeCollection.remove_notes(note_ids)` — remove notes and their cards from `self.notes`

**Interface:**
```python
class FakeSched:
    def __init__(self, col):
        self._col = col
    def suspend_cards(self, card_ids):
        ids = set(card_ids)
        for note in self._col.notes:
            for card in note._cards:
                if card.id in ids:
                    card.suspended = True
    def unsuspend_cards(self, card_ids):
        ids = set(card_ids)
        for note in self._col.notes:
            for card in note._cards:
                if card.id in ids:
                    card.suspended = False

class FakeCollection:
    def __init__(self):
        ...
        self.sched = FakeSched(self)
    def remove_notes(self, note_ids):
        ids = set(note_ids)
        self.notes = [n for n in self.notes if n.id not in ids]
```

**Verify:**
- RED: Write a test that creates a note, suspends its cards via `col.sched.suspend_cards()`, asserts `card.suspended is True`. Run → fails (no `sched` attribute).
- GREEN: Implement the above. Run → passes.
- REFACTOR: None needed — straightforward infrastructure.
- `python3 -m pytest tests -v` → all existing tests still pass.

**Commit:** `Add fake collection suspend/delete support for archive tests`

---

## Task 2: `pull_archived()` and `pull_archived_all()` HTTP functions

**Files:**
- `Modify:` `sync.py` — after `pull_sets()` (~line 350, after the `pull_sets` function ends)
- `Modify:` `tests/test_sync.py` — new test class `PullArchivedTests`

**What changes:**

`pull_archived()` — single-page HTTP GET:
```python
def pull_archived(server_url, token, timeout=120, opener=None, addon_version=None, set_id=None, offset=None, limit=None):
    """GET {serverUrl}/api/anki-sync/archived with the bearer token.

    Returns the parsed payload {sets, words, tombstones, total}.
    Returns None on HTTP 404 (server without the endpoint).
    401 maps to TokenInvalidError/TokenExpiredError like pull_sets().
    """
```
- URL: `{server_url}/api/anki-sync/archived`
- Query params: `set=<id>`, `offset=<n>`, `limit=<n>` (only when not None)
- Headers: `Authorization: Bearer <token>`, `X-GA-Addon-Version: <version>`
- 404 → return `None`
- 401 → `_raise_for_401(e)` (same as `pull_sets`)
- Other HTTP errors → `_http_sync_error(e)`
- URLError → `SyncError("Could not reach the server: %s" % e.reason)`

`pull_archived_all()` — eager paging (ADR-5). **The server paginates the `words` list only.** `sets` and `tombstones` are taken from the FIRST page only (they are not paginated — if the server repeats them on subsequent pages, they are ignored after the first). Only `words` accumulates across pages. Stop condition: accumulated word count >= `total` (where `total` is the total word count reported by the server).

```python
def pull_archived_all(server_url, token, timeout=120, opener=None, addon_version=None, set_id=None, page_size=200):
    """Fetch ALL pages of the archived endpoint. Returns merged payload
    {sets, words, tombstones, total} or None on 404.

    Pagination semantics:
    - `sets` and `tombstones` are taken from the FIRST page only.
      Subsequent pages' sets/tombstones arrays are ignored.
    - `words` accumulates across all pages.
    - Stop when: len(accumulated_words) >= total, or a page returns no words,
      or total is None (no paging support — single response is complete).
    """
```

Algorithm:
1. First call: `pull_archived(offset=0, limit=page_size)`. If `None` (404), return `None`.
2. Take `sets` and `tombstones` from the first response only.
3. Accumulate `words` from the first response.
4. If `total` is None or `len(words) >= total` or the page returned no words, stop.
5. Otherwise, loop: `pull_archived(offset=len(accumulated_words), limit=page_size)`,
   accumulate `words` only (ignore `sets`/`tombstones` from subsequent pages).
6. Stop when: `len(accumulated_words) >= total`, or a page returns no words.
7. Return `{sets, words, tombstones, total}` with the first page's `sets`/`tombstones`
   and all accumulated `words`.

**Verify:**
- RED: Write tests using a mock `opener` that returns canned responses:
  - Single page (total <= limit) → returns payload
  - Multi-page words (total > limit) → fetches all pages, accumulates only `words`
  - Multi-page with repeated `sets`/`tombstones` on subsequent pages → only first page's `sets`/`tombstones` are kept, no duplicates
  - 404 → returns None
  - 401 → raises TokenInvalidError
  - Invalid entry id in response → skipped (sanitize_entry_id)
- Run → fails (functions don't exist).
- GREEN: Implement both functions. Run → passes.
- `python3 -m pytest tests -v` → all tests pass.

**Commit:** `Add pull_archived() and pull_archived_all() HTTP functions`

---

## Task 3: Collection operation helpers

**Files:**
- `Modify:` `sync.py` — after `move_cards_to_deck()` (~line 700, in the "writing notes" section)
- `Modify:` `tests/test_sync.py` — new test class `CollectionHelperTests`

**What changes:**

Constant:
```python
ARCHIVE_SUSPEND_TAG = "ga_arch_suspended"
```

Functions:
```python
def suspend_note_cards(col, note):
    """Suspend all cards of a note via the public scheduler API."""
    card_ids = [c.id for c in note.cards()]
    if card_ids:
        col.sched.suspend_cards(card_ids)

def unsuspend_note_cards(col, note):
    """Unsuspend all cards of a note via the public scheduler API."""
    card_ids = [c.id for c in note.cards()]
    if card_ids:
        col.sched.unsuspend_cards(card_ids)

def delete_notes_by_tag(col, tag):
    """Find notes by tag and delete them. Returns count deleted.
    Used ONLY for global tombstones (scope == 'global')."""
    note_ids = col.find_notes("tag:%s" % tag)
    if note_ids:
        col.remove_notes(note_ids)
    return len(note_ids)
```

**Verify:**
- RED: Write tests:
  - `suspend_note_cards` suspends all cards of a note
  - `unsuspend_note_cards` unsuspends all cards
  - `delete_notes_by_tag` removes notes and returns count
  - `delete_notes_by_tag` with no matching notes returns 0
- Run → fails (functions don't exist).
- GREEN: Implement. Run → passes.
- `python3 -m pytest tests -v` → all tests pass.

**Commit:** `Add collection helpers for card suspension and note deletion`

---

## Task 4: `apply_archive_signal()`

**Files:**
- `Modify:` `sync.py` — after the collection helpers from Task 3
- `Modify:` `tests/test_sync.py` — new test class `ApplyArchiveSignalTests`

**What changes:**

```python
def apply_archive_signal(col, archived_payload):
    """Process the archived payload against the collection.

    - words: suspend cards, add ARCHIVE_SUSPEND_TAG to note
    - tombstones with scope='global': delete notes
    - tombstones with scope='set:<id>': suspend cards only (ADR-6)
    - sets array: informational only (server cascades to words)

    Returns {"suspended": n, "deleted": n, "skipped": n}.
    """
```

Logic:
1. Build a set of archived entry ids from `payload["words"]` (validated)
2. For each word in `words`: find notes by `tag:ga_<id>` (and `tag:lls_<id>` legacy), suspend cards, add tracking tag
3. For each tombstone:
   - `scope == "global"`: `delete_notes_by_tag(col, "ga_<entryId>")` → count as deleted
   - `scope == "set:<setId>"`: find notes by tag, suspend cards + add tracking tag → count as suspended
   - Invalid entry id → count as skipped
4. Return counts dict

**Verify:**
- RED: Tests covering:
  - Word archived → cards suspended, tracking tag added
  - Global tombstone → note deleted, count in `deleted`
  - Set tombstone → cards suspended (NOT deleted), count in `suspended`
  - Invalid entry id → skipped, count in `skipped`
  - Tombstone for non-existent note → skipped silently
  - Legacy `lls_<id>` tag → note found and suspended
- Run → fails.
- GREEN: Implement. Run → passes.
- `python3 -m pytest tests -v` → all tests pass.

**Commit:** `Add apply_archive_signal() for processing archived payload`

---

## Task 5: `unsuspend_restored()`

**Files:**
- `Modify:` `sync.py` — after `apply_archive_signal()`
- `Modify:` `tests/test_sync.py` — new test class `UnsuspendRestoredTests`

**What changes:**

```python
def unsuspend_restored(col, archived_payload):
    """Unsuspend notes carrying ARCHIVE_SUSPEND_TAG whose entry is no
    longer archived (restored on server).

    Finds notes by tag:ga_arch_suspended, extracts entry id from their
    ga_<id> tag, and unsuspends those not in the archived words list
    (and not in a global tombstone). Removes the tracking tag.

    Returns the unsuspended count.
    """
```

Logic:
1. Build set of archived entry ids from `payload["words"]`
2. Build set of globally-tombstoned entry ids from `payload["tombstones"]` where `scope == "global"`
3. Find all notes with `tag:ga_arch_suspended`
4. For each note: extract entry id from its `ga_<id>` tag (or `lls_<id>` legacy)
5. If entry id NOT in archived set AND NOT in global tombstone set:
   - `unsuspend_note_cards(col, note)`
   - Remove `ga_arch_suspended` from `note.tags`
   - `col.update_note(note)`
   - Increment unsuspended count
6. Return count

**Verify:**
- RED: Tests covering:
  - Note with tracking tag, entry NOT in archived list → unsuspended, tag removed
  - Note with tracking tag, entry IN archived list → stays suspended
  - Note with tracking tag, entry in global tombstone → stays (will be deleted by apply_archive_signal)
  - Note with tracking tag but no `ga_<id>` tag → skipped (can't cross-reference)
- Run → fails.
- GREEN: Implement. Run → passes.
- `python3 -m pytest tests -v` → all tests pass.

**Commit:** `Add unsuspend_restored() for restored entries`

---

## Task 6: `sync_all()` archive phase integration

**Files:**
- `Modify:` `sync.py` — `sync_all()` function (~line 1200, between notes phase and audio phase)
- `Modify:` `tests/test_sync.py` — new test class `SyncAllArchiveTests`

**What changes:**

In `sync_all()`, after the notes phase (after the `for s in sets or []:` loop) and before the audio phase (before `if not pending:`):

```python
    # ---- Archive phase (ADR-2: after notes, before audio) ----
    archive_result = {"suspended": 0, "unsuspended": 0, "deleted": 0, "skipped": 0}
    try:
        archived_payload = pull_archived_all(
            server_url, token, timeout=timeout, opener=opener, addon_version=addon_version,
        )
        if archived_payload is not None:
            applied = apply_archive_signal(col, archived_payload)
            unsuspended = unsuspend_restored(col, archived_payload)
            archive_result["suspended"] = applied["suspended"]
            archive_result["deleted"] = applied["deleted"]
            archive_result["skipped"] = applied["skipped"]
            archive_result["unsuspended"] = unsuspended
    except (TokenInvalidError, TokenExpiredError):
        raise  # token errors always propagate
    except SyncError as e:
        # Archive phase failure should NOT abort the sync — log and continue.
        failures.append({"deck": "Archive", "error": str(e)})
```

At the end of `sync_all()`, the return dict gains an `archive` key:
```python
    return {"decks": decks, "failures": failures, "archive": archive_result}
```

(Also update the early return `if not pending: return {"decks": decks, "failures": failures}` to include the archive key.)

**Verify:**
- RED: Tests using a mock opener that returns canned responses for both the glossary pull and the archived endpoint:
  - Archived endpoint 404 → sync completes, `archive` key all zeros, existing behavior preserved
  - Archived endpoint returns words → cards suspended, counts in result
  - Archived endpoint returns global tombstone → notes deleted, counts in result
  - Existing sync behavior (notes created, audio fetched) unchanged
- Run → fails.
- GREEN: Implement. Run → passes.
- `python3 -m pytest tests -v` → all tests pass.

**Divergence (recorded in commit):** The test helper `_standard_routes()` in
`tests/test_sync.py` was extended with an `archived` parameter (default:
404, simulating an old server). This was necessary because the existing
`sync_all` tests use a strict `_router` that raises `AssertionError` on
unexpected URLs — adding the archive phase call to `sync_all()` would
break all of them without a route for `/api/anki-sync/archived`.

**Commit:** `Integrate archive phase into sync_all()`

---

## Task 7: `result_message()` archive counts display

**Files:**
- `Modify:` `sync.py` — `result_message()` function (~line 280)
- `Modify:` `tests/test_sync.py` — new test class `ResultMessageArchiveTests`

**What changes:**

In `result_message()`, after building the footer but before the final return, add:

```python
    archive = result.get("archive") or {}
    archive_parts = []
    if archive.get("suspended"):
        archive_parts.append("%d suspended" % archive["suspended"])
    if archive.get("unsuspended"):
        archive_parts.append("%d unsuspended" % archive["unsuspended"])
    if archive.get("deleted"):
        archive_parts.append("%d deleted" % archive["deleted"])
    archive_note = ""
    if archive_parts:
        archive_note = "<br><br><b>Archive:</b> " + ", ".join(archive_parts)
```

Then include `archive_note` in the final return string (after the footer, before RESTART_NOTE or as appropriate).

**Verify:**
- RED: Tests:
  - Result with non-zero archive counts → message contains "Archive:" section
  - Result with zero archive counts → no "Archive:" section
  - Result without "archive" key (old format) → no error, no section
- Run → fails.
- GREEN: Implement. Run → passes.
- `python3 -m pytest tests -v` → all tests pass.

**Commit:** `Show archive counts in sync result message`

---

## What this could break

1. **`sync_all()` progress dialog flow** — adding the archive phase between notes and audio changes the phase sequence. The progress dialog's `on_progress` callback expects phase labels; the archive phase doesn't emit progress updates. This is fine (the phase is quick) but the dialog total might be slightly off. **Mitigation:** archive phase doesn't call `on_progress`, so the dialog just pauses briefly.

2. **Fake collection vs real Anki behavior** — `col.sched.suspend_cards()` on a real collection may have side effects the fake doesn't model (e.g., rescheduling, queue changes). The fake only sets a `suspended` flag. **Mitigation:** the real-Anki regression check (`tools/anki-addon-check/sync_check.py`) should be extended to verify suspension works on a real collection.

3. **Tracking tag edge case** — if a user manually removes the `ga_<id>` tag from a note but leaves `ga_arch_suspended`, the cross-reference in `unsuspend_restored()` breaks. The note won't be auto-unsuspended. **Mitigation:** documented as a known limitation (ADR-4). User can unsuspend manually.

4. **Result dict shape change** — `sync_all()` now always returns an `archive` key. Any code that iterates over the result dict keys or expects a specific shape could break. **Mitigation:** `result_message()` already handles missing keys gracefully (uses `.get()`).

## Riskiest step

**Task 6 (sync_all integration)** is the riskiest because it modifies the core sync flow — the most complex function in the codebase. A mistake here could break all sync functionality. **Mitigation:** Task 6 has comprehensive tests with mock openers covering both the happy path and the 404 fallback. The existing test suite (all pre-existing tests) must pass after this task — they serve as the regression guard.

**Task 3 (collection helpers)** is the second riskiest because the fake collection's `sched.suspend_cards()` may not perfectly mirror real Anki behavior. **Mitigation:** the real-Anki regression check should be extended in a follow-up task.

## Deliberate non-choices

- **No `?since=` cursor** — chosen eager paging (ADR-5) for simplicity at home-server scale.
- **No per-deck archive counts** — archive signal is global, not per-deck (ADR-3).
- **No `aqt.operations` wrappers** — background sync doesn't need undo integration (ADR-1).
- **No `ga_arch_suspended_<id>` tag** — plain marker tag is simpler; entry id is in sibling tag (ADR-4).
- **No set-scope deletion** — only global tombstones delete notes (ADR-6).
- **No changes to `dialog.py`, `config.json`, `manifest.json`, `build.sh`, `__init__.py`** — all unchanged per spec.

## Verification plan

The ladder validate-change will run:

1. `python3 -m pytest tests -v` — all unit tests pass (existing + new)
2. `bash build.sh` — .ankiaddon package builds successfully
3. Real-Anki smoke test: install the .ankiaddon in a throwaway Anki collection, run sync against a server with the archived endpoint, verify cards suspend/unsuspend/delete correctly
4. AC1–AC14: each acceptance criterion verified individually

## Done vs plan

All 7 tasks implemented as planned on branch `anki-archive-sync`.

| Task | Status | Commit |
|------|--------|--------|
| 1. Fake collection suspend/delete support | As planned | `cbe2bf2` |
| 2. `pull_archived()` + `pull_archived_all()` | As planned | `b102192` |
| 3. Collection operation helpers | As planned | `2f81c96` |
| 4. `apply_archive_signal()` | As planned | `a289966` |
| 5. `unsuspend_restored()` | As planned | `e050a0e` |
| 6. `sync_all()` archive phase integration | **Diverged** (see below) | `afd3ef6` |
| 7. `result_message()` archive counts | As planned | `3549815` |

**Divergence in Task 6:** The test helper `_standard_routes()` in
`tests/test_sync.py` was extended with an `archived` parameter (default:
404). This was necessary because existing `sync_all` tests use a strict
`_router` that raises `AssertionError` on unexpected URLs — adding the
archive phase call would break all of them without a route for
`/api/anki-sync/archived`. The divergence was recorded in plan.md in the
same commit (`afd3ef6`).

**Verification results:**
- `python3 -m pytest tests -v`: **171 passed** (36 new tests across
  FakeCollectionSuspendDeleteTests, PullArchivedTests,
  CollectionHelperTests, ApplyArchiveSignalTests, UnsuspendRestoredTests,
  SyncAllArchiveTests, ResultMessageArchiveTests)
- `bash build.sh`: **succeeds** — .ankiaddon package built with all
  expected files

**Files modified:**
- `sync.py` — new functions: `pull_archived()`, `pull_archived_all()`,
  `suspend_note_cards()`, `unsuspend_note_cards()`, `delete_notes_by_tag()`,
  `apply_archive_signal()`, `unsuspend_restored()`; constant
  `ARCHIVE_SUSPEND_TAG`; `sync_all()` archive phase; `result_message()`
  archive section
- `tests/test_sync.py` — FakeCard `suspended` attr, FakeSched class,
  FakeCollection `sched`/`remove_notes()`, `_standard_routes()` archived
  param, 7 new test classes
- `docs/sdlc/2026-12-30-anki-archive-sync/plan.md` — divergence note

**Files NOT modified** (as planned): `dialog.py`, `config.json`,
`manifest.json`, `build.sh`, `__init__.py`.
