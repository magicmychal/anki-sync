# Validation: Counter-based progress during Anki sync

Status: approved

From: `intent.md`, `spec.md`, `research.md`, and `plan.md` (all approved)
Branch: `fix/deck-name-id-compat`
Version: `1.7.0` (explicit owner release request)

## Verification ladder

### 1. Development dependencies and unit tests

- `python3 -m pip install -r requirements-dev.txt` — **exit 0**. pytest 9.2.0
  and its dependencies were already satisfied; no dependency was added.
- `python3 -m pytest tests -v` — **exit 0**:
  **236 passed, 10 subtests passed**.
- Focused progress/archive/audio/migration/security selection:
  `python3 -m pytest tests/test_sync.py -k 'Progress or PullArchived or SyncAllArchive or NotesFirstSyncAll or MigrationProgress or MediaMigration or DeckMigration or DeckFallback or ValidateServerUrl or DialogImport' -v`
  — **exit 0**: **84 passed, 152 deselected, 10 subtests passed**.
- Captured logs: `/tmp/anki-release-1.7.0-pytest.log` and
  `/tmp/anki-progress-validation-focused.log`.

The implementation tasks used RED/GREEN cycles. The final focused tests cover
phase units, archive paging/tombstones, archive completion ordering, audio
request/retry ordering, migration helper compatibility, the four migration
phases, and the existing deck/media protections.

### 2. Package build

- `bash build.sh` — **exit 0**: `built dist/genau-academy-sync.ankiaddon`.
- `unzip -l dist/genau-academy-sync.ankiaddon` — **exit 0**. The archive has
  exactly six root files: `README.md`, `__init__.py`, `config.json`,
  `dialog.py`, `manifest.json`, and `sync.py`.
- The packaged manifest is `human_version: 1.7.0` and
  `min_point_version: 50`. The version bump was explicitly requested by the
  owner; `config.json` is unchanged.
- Local package SHA-256: `f37b1abf976f7e9fd54dd3ed493be02e65e1fad6eaf64d518add05734b4fa547`.
- Build log: `/tmp/anki-release-1.7.0-build.log`.

### 3. Real-Anki automated regression

Each row used a separate official-wheel environment under
`/tmp/anki-decknameid-research/`, extracted the `1.7.0` `.ankiaddon`, and ran
`tools/anki-addon-check/sync_check.py --addon-dir <extracted-package>`.
The Anki package version was queried with `importlib.metadata.version("anki")`;
every run exited 0 and printed `ALL OK` after all 13 cases.

| Installed Anki package | Exit | Result | Log |
|---|---:|---|---|
| 2.1.50 | 0 | `ALL OK` | `/tmp/anki-release-1.7.0-anki-2.1.50.log` |
| 26.09.5 | 0 | `ALL OK` | `/tmp/anki-release-1.7.0-anki-26.09.5.log` |
| 26.11 | 0 | `ALL OK` | `/tmp/anki-release-1.7.0-anki-26.11.log` |

The harness checks audio progress before the first audio request and its
final `(2, 2)` event, archive retrieval `(1, 2)` and completion `(2, 2)` with
real suspend/delete behavior, and the direct migration sequence
`(1, 4) → (2, 4) → (3, 4) → (4, 4)` while preserving rename/media behavior.
These are backend collection checks, not a substitute for the owner's GUI
confirmation below.

### 4. Manual Anki smoke test

**Pass (owner-reported).** The owner confirmed that the built add-on works in
the Anki GUI ("all works") following the package check. This closes the
interactive GUI gate for the release candidate. The confirmation was general
rather than a phase-by-phase log; the automated cases above provide the
detailed archive, audio, and migration evidence.

## Acceptance criteria

| Criterion | Verdict | Evidence |
|---|---|---|
| AC1 — archive count-based retrieval and completion | **Pass (automated)** | `PullArchivedTests` single/multi-page, tombstone-only, missing-total, empty/404, and later-empty-page cases; `SyncAllArchiveTests` archive events; real-Anki case 12. |
| AC2 — archive phase remains represented through local processing | **Pass (automated)** | `test_archive_progress_completion_follows_local_processing` verifies retrieval before suspension/deletion and completion afterward; real-Anki case 12 preserves result counts. |
| AC3 — old-server 404 fallback | **Pass (automated)** | `test_archived_404_skips_archive_phase` and `test_archive_progress_empty_and_404_emit_nothing`; existing zeroed archive result and sync continuation remain green. |
| AC4 — four-phase migration progress | **Pass (automated)** | `test_migrate_collection_reports_four_phases`, `test_legacy_sync_emits_fixed_migration_counter`, and real-Anki case 13; existing migration tests remain green. |
| AC5 — clean collection emits no migration label | **Pass (automated)** | `test_clean_sync_does_not_emit_migration_label` and the clean object-results control. |
| AC6 — audio progress before requests and during writes | **Pass (automated)** | `test_audio_progress_precedes_request_and_ends_at_total`, `test_audio_progress_precedes_retry_attempts`, and `test_unchanged_resync_emits_no_audio_progress`; real-Anki cases 6–7. |
| AC7 — archive mutations and counts preserved | **Pass (automated)** | Existing suspend/unsuspend/global-tombstone tests plus `test_ac10_restore_unsuspend_then_field_updates_propagate`; real-Anki case 12 checks one suspended note and one deleted tombstoned note. |
| AC8 — escaped labels through the main-thread progress path | **Pass (owner-reported)** | Code inspection confirms `update_dialog()` retains `html.escape()` and `mw.taskman.run_on_main`, and phase units are fixed add-on text. The owner confirmed the GUI check works. |
| AC9 — paging, empty, tombstone-only, and partial archive cases | **Pass (automated)** | `PullArchivedTests` and `SyncAllArchiveTests` cover first-page tombstones exactly once, no duplicate/dropped words, no empty/404 events, and no forced completion for a partial payload. |

The owner-reported GUI confirmation is separate from the automated Pass
verdicts above and is recorded explicitly rather than inferred from backend
tests.

## Security checklist

| Check | Verdict | Evidence |
|---|---|---|
| No secrets in the diff | **Pass** | Reviewed the branch diff and changed code; no credential values or new private URLs were added. Test URLs/tokens are placeholders only. |
| Config changes contain no real tokens | **Pass** | `config.json` is unchanged and its token default remains empty. |
| New config values documented | **N/A** | No config values were added. |
| Bearer token never logged | **Pass (unchanged)** | No token print/logging matches were found in `sync.py`, `dialog.py`, or `__init__.py`; no token-handling code was changed. |
| Token excluded from error messages | **Pass (unchanged)** | No token or error-handling code was changed; progress labels use fixed phase text. |
| Token stored only in add-on config | **Pass (unchanged)** | No config/storage code or add-on-created files were changed. |
| HTTPS enforcement preserved | **Pass (unchanged)** | `config.json` retains an `https://` default; `ValidateServerUrlTests` remain green. |
| Server response validation preserved | **Pass (unchanged)** | No response-parsing or entry-ID validation code was changed; the full suite and real-Anki checks pass. |
| No SSL verification bypass | **Pass** | Scan found no `verify=False`, `CERT_NONE`, or `check_hostname` bypass. |
| No unapproved Python dependency | **Pass** | No dependency manifest changed; only the existing development requirements were installed. |
| New dependency compatibility/license | **N/A** | No add-on dependency was introduced. The harness uses the already-required official Anki wheel. |
| Public/documented Anki APIs only | **Pass** | The change uses existing public collection/scheduler/note APIs and the public `QUEUE_TYPE_SUSPENDED` constant in the local harness; no private module or raw SQL was added. |
| Collection mutations use safe existing paths | **Pass** | Archive and migration mutations remain on the existing guarded public API paths; no new deletion path was added. |
| Background threading/progress APIs preserved | **Pass (code path + owner GUI confirmation)** | `update_dialog()` still marshals through `mw.taskman.run_on_main`; no raw Qt threading or auto-close/reset change was added. The owner confirmed the GUI check works. |

## Verdict

**Automated validation: PASS** for the `1.7.0` unit suite, focused progress
tests, package build, and extracted-package real-Anki regression on 2.1.50,
26.09.5, and 26.11.

**Full release-candidate sign-off: PASS.** The owner confirmed the manual GUI
check works, and all automated acceptance/security evidence is recorded above.
The GitHub release is authorized for `anki-addon-v1.7.0`; CI will publish it
when the release pull request is merged to `main`.
