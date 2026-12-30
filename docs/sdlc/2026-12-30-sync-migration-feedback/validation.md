# Validation: sync migration feedback, deck migration, and archived-note summary

Status: draft

From: `plan.md` (2026-12-30, approved) · `spec.md` (approved) · `research.md` (approved)
Branch: `sync-migration-feedback`
Version: `1.6.1` (explicit owner release request; no GitHub release published)

## Verification ladder

### 1. Unit tests

```
$ python3 -m pytest tests -v
============================= 209 passed in 0.15s ==============================
```

**Result: PASS** — 209 tests passed, including the new migration, fallback,
media, progress, and archive-count regressions.

### 2. Build and package

```
$ bash build.sh
built dist/genau-academy-sync.ankiaddon
```

The resulting `dist/genau-academy-sync.ankiaddon` was opened and verified to
contain `__init__.py`, `sync.py`, `manifest.json`, and the other five expected
root files (32,647 bytes). The packaged `manifest.json` contains
`human_version: 1.6.1`. No package dependencies were added.

**Result: PASS.**

### 3. Real-Anki automated check

```
$ python3 tools/anki-addon-check/sync_check.py
FAIL: the official `anki` wheel is required — see README.md in this directory
```

**Result: PENDING — NOT RUN.** No Anki wheel or Anki application runtime is
available on this machine. Cases 8–11 were added for legacy rename, target
collision merge, destructive fallback, and media/note migration, but they have
not executed against a real collection.

### 4. Manual Anki smoke test

**Result: PENDING — NOT PERFORMED.** The following must be checked on a
throwaway collection before full sign-off:

- legacy sync displays **Migration in progress…** before migration and clean
  sync does not display it;
- old-deck rename and target collision merge preserve notes/cards/media;
- the approved fallback removes only the failed legacy deck subtree and
  preserves target/unrelated data;
- the summary shows **N notes archived**, counting unique notes rather than
  cards.

## Acceptance criteria evidence

| AC | Evidence | Result |
|----|----------|--------|
| AC1 — legacy migration feedback | `MigrationProgressTests::test_legacy_sync_emits_migration_label_before_migration`, `test_migration_label_precedes_notes_label` | Unit PASS |
| AC2 — clean sync has no migration label | `MigrationProgressTests::test_clean_sync_does_not_emit_migration_label` | Unit PASS |
| AC3 — rename/merge preserves data | `DeckMigrationTests` rename, collision, nested, and unrelated-deck tests; real cases 8–9 added | Unit PASS; real-Anki PENDING |
| AC4 — narrowly scoped fallback | `DeckFallbackTests::test_fallback_preserves_target_and_unrelated_decks`, stale-ID, API-error, and filtered-descendant tests; real case 10 added | Unit PASS; real-Anki PENDING |
| AC5 — unrelated errors do not trigger fallback | `DeckFallbackTests::test_unrelated_migration_error_does_not_remove_deck`, `test_merge_api_error_does_not_remove_deck`, and `test_rename_failure_without_target_does_not_remove_deck` | Unit PASS |
| AC6 — unique archived-note summary | `ApplyArchiveSignalTests::test_multiple_archived_notes_count_unique_notes`, `SyncAllArchiveTests::test_archived_words_suspend_cards`, `ResultMessageArchiveTests::test_existing_archive_labels_remain` | Unit PASS |
| AC7 — multiple cards count once | `ApplyArchiveSignalTests::test_archived_note_with_multiple_cards_counts_once` | Unit PASS |
| AC8 — older result objects remain compatible | `ResultMessageArchiveTests::test_old_result_without_archived_notes_is_compatible`, `test_missing_archive_key_no_error` | Unit PASS |

## Security checklist

| Check | Evidence | Result |
|-------|----------|--------|
| No secrets in the diff | Changes are limited to migration code, tests, real-Anki checks, and SDLC documents. No tokens, keys, or passwords were added. | Pass |
| Bearer token handling unchanged | No token logging or token-bearing error messages were added; HTTPS configuration is unchanged. | Pass |
| Stdlib and bundled APIs only | Uses Python stdlib (`os`, `re`) and existing Anki public APIs; no new package dependency. | Pass |
| Public Anki APIs only | Deck enumeration/rename/remove, card lookup/movement, note field access, media directory/read/write, and model persistence use public APIs. No raw SQLite or private backend modules. | Pass |
| Destructive scope restricted | Fallback requires an attempted target-collision merge with `SyncError`/`RuntimeError`; rename-only and API/programming errors surface without deletion. Current identity and filtered descendants are revalidated before removal. | Pass |
| Existing media protected | Destination checks use both `media.have()` and filesystem existence; old media is retained and targeted Audio-tag rewriting is used. | Pass |
| Version bump authorized | Explicit owner request bumped `human_version` from `1.6.0` to `1.6.1`; `config.json` is unchanged and no GitHub release was published. | Pass |

## Verdict

**Automated unit and packaging validation: PASS.** All 209 unit tests pass and
the `.ankiaddon` builds successfully with version `1.6.1`. The independent
review findings were addressed in commit `622859a`.

**Full sign-off: PENDING.** The real-Anki automated cases and the manual
throwaway-collection smoke test have not run because no Anki runtime is
available. Do not treat this document as final release approval until those
checks are performed and recorded.
