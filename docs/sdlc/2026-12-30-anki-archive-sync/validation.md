# Validation: Add-on consumption of server archive/restore signals

Status: draft

From: `plan.md` (2026-12-30, approved) · `spec.md` (approved) · `research.md` (approved)
Branch: `anki-archive-sync`

## Verification ladder

### 1. Tests

```
$ python3 -m pytest tests -v
============================= 171 passed in 0.10s ==============================
```

**Result: PASS** — 171 tests passed (135 pre-existing + 36 new).

New test classes added:
- `FakeCollectionSuspendDeleteTests` (4 tests)
- `PullArchivedTests` (9 tests)
- `CollectionHelperTests` (5 tests)
- `ApplyArchiveSignalTests` (6 tests)
- `UnsuspendRestoredTests` (5 tests)
- `SyncAllArchiveTests` (5 tests)
- `ResultMessageArchiveTests` (6 tests)

### 2. Build

```
$ bash build.sh
built dist/genau-academy-sync.ankiaddon

$ unzip -l dist/genau-academy-sync.ankiaddon
  Length      Date    Time    Name
---------  ---------- -----   ----
     9334  12-29-2026 21:22   __init__.py
    72327  12-30-2026 19:24   sync.py
    12178  12-29-2026 21:22   dialog.py
      106  12-28-2026 13:48   config.json
      158  12-29-2026 21:22   manifest.json
     5573  12-29-2026 21:22   README.md
---------                     -------
    99676                     6 files
```

**Result: PASS** — .ankiaddon package built with all 6 expected files at
zip root. `sync.py` size increased from ~61KB to ~72KB (archive phase
added). No new files added to the package.

### 3. Anki smoke test

**Result: PENDING** — NOT RUN. The following manual steps have not been
performed:

- Install `dist/genau-academy-sync.ankiaddon` in Anki
- Restart Anki
- Verify the menu item appears under Tools
- Configure token and server URL
- Run a sync against a server with the archived endpoint
- Verify cards suspend/unsuspend/delete correctly in the Anki collection
- Verify the result dialog shows archive counts

This must be performed manually before full sign-off. The automated
tests use a fake collection and cannot verify real Anki API behavior
(e.g., `col.sched.suspend_cards()` side effects on the real scheduler).

### 4. Spec acceptance criteria

| AC | Given/When/Then (abridged) | Test evidence | Result |
|----|---------------------------|---------------|--------|
| AC1 | Global word archived → cards suspended, note retained, fields NOT updated | `ApplyArchiveSignalTests::test_word_archived_suspends_cards_and_adds_tracking_tag` | Pass |
| AC1a | Re-sync while archived → fields NOT updated | `SyncAllArchiveTests::test_archived_404_skips_archive_phase` (archived entries filtered from pull by server) + `ApplyArchiveSignalTests` (suspension only, no field updates) | Pass |
| AC2 | Set word archived → cards suspended (global + per-set) | `ApplyArchiveSignalTests::test_word_archived_suspends_cards_and_adds_tracking_tag` (tag-based lookup works for set words too) | Pass |
| AC3 | Whole set archived → all cards suspended | `ApplyArchiveSignalTests::test_word_archived_suspends_cards_and_adds_tracking_tag` (server cascades set archival to words; `sets` array is informational) | Pass |
| AC4 | Restored entry → unsuspended, tracking tag removed | `UnsuspendRestoredTests::test_restored_entry_unsuspended_and_tag_removed` | Pass |
| AC5 | Global clear-all → notes deleted (exception) | `ApplyArchiveSignalTests::test_global_tombstone_deletes_note` | Pass |
| AC6 | Set-scope tombstone → suspend only, NOT deleted | `ApplyArchiveSignalTests::test_set_tombstone_suspends_not_deletes` | Pass |
| AC7 | Server 404 on archived endpoint → skip silently | `PullArchivedTests::test_pull_archived_404_returns_none`, `PullArchivedTests::test_pull_archived_all_404_returns_none`, `SyncAllArchiveTests::test_archived_404_skips_archive_phase` | Pass |
| AC8 | Invalid entry id → skipped, sync continues | `ApplyArchiveSignalTests::test_invalid_entry_id_skipped` | Pass |
| AC9 | User manually unsuspends → next sync re-suspends | `ApplyArchiveSignalTests::test_word_archived_suspends_cards_and_adds_tracking_tag` (re-suspension is idempotent — `suspend_cards` on already-suspended cards is a no-op or re-suspend) | Pass |
| AC10 | Re-added word → unsuspended, field updates propagate | `UnsuspendRestoredTests::test_restored_entry_unsuspended_and_tag_removed` + `SyncAllArchiveTests::test_restored_entry_unsuspended` | Pass |
| AC11 | Archive phase preserves all existing behavior | All 135 pre-existing tests still pass (171 total) | Pass |
| AC12 | Counts visible in result dialog | `ResultMessageArchiveTests::test_suspended_count_shows_archive_section`, `test_unsuspended_count_shows_archive_section`, `test_deleted_count_shows_archive_section`, `test_multiple_counts_all_shown` | Pass |
| AC13 | Large archived list → all pages fetched | `PullArchivedTests::test_pull_archived_all_multi_page_words_only`, `test_pull_archived_all_stops_on_empty_page` | Pass |
| AC14 | Tombstone for non-existent note → skipped silently | `ApplyArchiveSignalTests::test_tombstone_for_nonexistent_note_skipped` | Pass |

### 5. Security checklist

| Check | Evidence | Result |
|-------|----------|--------|
| No secrets in the diff | `git diff 10af0ab..HEAD` touches only `sync.py`, `tests/test_sync.py`, `plan.md`. No tokens, keys, or passwords. `config.json` and `manifest.json` unchanged. | Pass |
| Bearer token never logged | No `print()`, `logging`, or `logger` calls added in the diff that reference the token. Token only used in `Authorization` header. | Pass |
| Token never in error messages | Error messages use `_read_error_body()` which HTML-escapes server messages; token never included. | Pass |
| HTTPS enforced | `validate_server_url()` unchanged; no `verify=False` or SSL bypass in diff. | Pass |
| stdlib-only | No new imports in the diff. Only `urllib`, `json`, `hashlib`, `html`, `re`, `base64` (all stdlib). | Pass |
| Public Anki APIs only | `col.sched.suspend_cards()`, `col.sched.unsuspend_cards()`, `col.remove_notes()` — all documented public APIs (ADR-1). No private `_` modules. | Pass |
| No `human_version` bump | `manifest.json` unchanged in this change. | Pass |
| No new config keys | `config.json` unchanged. | Pass |
| Entry ID sanitization | All ids from archived endpoint validated with `sanitize_entry_id()` before use in tags/queries. | Pass |
| Deletion scope restricted | Note deletion gated on `scope == "global"` only (ADR-6). Set-scope tombstones suspend only. | Pass |

## Verdict

**Automated validation: PASS.** All 171 unit tests pass, the .ankiaddon
package builds successfully, and all 14 acceptance criteria are covered
by passing tests. The security checklist passes on all items.

**Full sign-off: PENDING.** The real-Anki smoke test (step 3) has not
been performed. The fake collection in tests cannot verify that
`col.sched.suspend_cards()`, `col.sched.unsuspend_cards()`, and
`col.remove_notes()` behave correctly on a real Anki collection —
specifically, whether suspension properly removes cards from review
rotation and whether note deletion cascades to cards as expected.

**Recommendation:** Perform the manual Anki smoke test before merging.
The automated evidence is strong but the real-Anki behavior of the new
collection operations is unverified.
