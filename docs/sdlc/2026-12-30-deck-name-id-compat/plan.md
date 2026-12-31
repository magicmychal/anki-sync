# Plan: DeckNameId compatibility during sync

Status: approved

Branch for all implementation commits: `fix/deck-name-id-compat` (the current
bug-fix branch; folder slug `deck-name-id-compat`). Do not replace it with a
new branch.

Goal: make every deck-enumeration consumer read Anki's `DeckNameId` objects
without unpacking errors while preserving tuple compatibility and all existing
migration, archive, and deletion protections.

Spec: `docs/sdlc/2026-12-30-deck-name-id-compat/spec.md` (approved)
Research: `docs/sdlc/2026-12-30-deck-name-id-compat/research.md` (approved,
ADR-1 through ADR-3)

## Global constraints

- Compatibility target: Anki **26.08, 26.09, and 26.11**, including patches.
  Retain the existing `min_point_version: 50` / Anki 2.1.50 floor; do not
  change `manifest.json` or `human_version` in this fix.
- Use public Anki APIs only, including `col.decks.all_names_and_ids()`.
  No raw SQLite, private backend modules, AnkiConnect, helper app, or new
  dependencies.
- Python 3.9+ with Python stdlib/PyQt only. `sync.py` remains importable
  outside Anki; do not add unguarded `aqt` or `anki` imports.
- Preserve HTTPS, bearer-token handling, note-shape parity, notes/cards/media,
  archive semantics, filtered-deck protections, and stale-ID revalidation.
- Do not introduce a new deletion path or weaken the existing destructive
  fallback restrictions.
- No server, config, dialog, build-script, CI, or release changes. In
  particular, leave `__init__.py`, `dialog.py`, `config.json`, `build.sh`,
  `.github/workflows/ci.yml`, and `manifest.json` unchanged unless a test
  demonstrates a separate gap.
- Fake-collection tests are not real-Anki evidence. Record real-version
  results honestly in `validation.md`; leave unavailable checks pending.

## Approved research decisions

- **ADR-1:** Add one dual-shape normalization helper. Read `.name` and `.id`
  from `DeckNameId` objects and retain `(name, id)` tuple handling.
- **ADR-2:** Keep tuple compatibility as a defensive AC2 requirement; do not
  raise the minimum Anki version or claim that official supported versions
  return tuples.
- **ADR-3:** Use temporary official Anki wheels for real-backend checks. The
  research probes ran on 2.1.50 and every listed target patch; full post-fix
  checks are still required.

## Common task cycle

Each implementation task follows RED-GREEN-REFACTOR: write the failing test,
run it and watch it fail, make the minimal implementation, run the targeted
test and watch it pass, refactor if needed, run `python3 -m pytest tests -v`,
and commit on `fix/deck-name-id-compat`. Test-only or verification tasks use
the recorded pre-fix negative control as RED evidence and do not introduce
production code. Every task must be independently reviewable; do not claim a
real-Anki result from the fake collection.

## Task 1 — Add object-shaped fake results and the shared normalizer

**Files**

- Modify: `tests/test_sync.py` — `FakeDecks` around lines 197–220 and
  `LegacyDetectionTests` around lines 431–510.
- Modify: `sync.py` — deck helpers around lines 1458–1465.

**What changes**

- Add a test-only `FakeDeckNameId` class with public `name` and `id`
  attributes and no `__iter__`, matching the observed non-iterable object.
- Add `FakeDecks.object_results`, default `False`, preserving the existing
  tuple-returning fake behavior. When true, `all_names_and_ids()` returns a
  list of `FakeDeckNameId` objects; when false it returns the existing list of
  `(name, id)` tuples.
- Add `sync._deck_name_id_pairs(entries)` with signature
  `def _deck_name_id_pairs(entries):`. It returns a list of `(name, id)` pairs
  for an iterable containing either shape. Object attributes are the primary
  path; tuple pairs remain supported. Empty and mixed iterables are valid.
  Do not catch broad exceptions or hide malformed-entry/API errors.
- Change `_legacy_deck_name_id_pairs(col)` to consume
  `_deck_name_id_pairs(col.decks.all_names_and_ids())`, retaining the existing
  `LEGACY_DECK_PREFIX` filter and return shape.

**Tests**

Add:

- `LegacyDetectionTests.test_legacy_deck_is_detected_with_object_results` —
  enable object mode, add a legacy deck, and assert the same detection and
  `(name, id)` result as the tuple control.
- `LegacyDetectionTests.test_deck_name_id_pairs_accept_mixed_and_empty_results`
  — cover object + tuple input and `[]`.
- `LegacyDetectionTests.test_clean_collection_with_object_results_has_no_legacy_data`
  — object mode with no decks remains clean.

Keep the existing tuple test as the backward-compatibility control.

**Verify**

- RED: run `python3 -m pytest tests/test_sync.py -k 'LegacyDetection or DeckNameId' -v`
  before the implementation; the object-result tests fail with the reported
  unpacking `TypeError` or missing helper.
- GREEN: run the same command after the minimal change; all listed tests pass.
- Run `python3 -m pytest tests -v`; all existing and new tests pass.
- Commit: `Normalize DeckNameId results for legacy detection`.

## Task 2 — Normalize filtered-descendant protection

**Files**

- Modify: `sync.py` — `_filtered_descendant_names()` around lines 1507–1515.
- Modify: `tests/test_sync.py` — `DeckMigrationTests` and `DeckFallbackTests`
  around lines 1768–2065.

**What changes**

- Change only the enumeration input to `_filtered_descendant_names()`: use
  `_deck_name_id_pairs(col.decks.all_names_and_ids())` before applying the
  existing child-prefix and filtered-deck type checks.
- Preserve the existing prefix, `by_name()` type check, return values, and
  migration blocking behavior. Do not alter rename, merge, or fallback
  deletion logic in this task.

**Tests**

Add:

- `DeckMigrationTests.test_filtered_descendant_protection_with_object_results`
  — object-mode parent and filtered child produce the existing structured
  blocked-deck issue, with no rename or remove call.
- `DeckFallbackTests.test_fallback_preserves_filtered_descendant_with_object_results`
  — object-mode fallback revalidation still skips removal when a filtered
  descendant would be affected.

Run the existing tuple-based filtered-deck and fallback tests unchanged as
regression controls.

**Verify**

- RED: the new object-mode tests fail before the consumer is normalized.
- GREEN: `python3 -m pytest tests/test_sync.py -k 'DeckMigration or DeckFallback' -v`
  passes, including all existing protection tests.
- Run `python3 -m pytest tests -v`; all tests pass.
- Commit: `Normalize filtered-descendant deck enumeration`.

## Task 3 — Normalize the child-deck guard and preserve stale-ID safety

**Files**

- Modify: `sync.py` — `_merge_deck_into_target()` around lines 1521–1533 and
  fallback revalidation through `_legacy_deck_name_id_pairs()`.
- Modify: `tests/test_sync.py` — `DeckMigrationTests` and `DeckFallbackTests`.

**What changes**

- Change the child-deck `any()` check to iterate over
  `_deck_name_id_pairs(col.decks.all_names_and_ids())`, preserving the existing
  `old_name + "::"` prefix check and `SyncError` behavior.
- Do not change `_cards_in_deck()`, `col.set_deck()`, `col.decks.remove()`, or
  the conditions authorizing `_fallback_failed_decks()`.
- Keep stale-ID revalidation and filtered-deck checks exactly as they are;
  normalization must not turn an API/programming error into a deletion signal.

**Tests**

Add:

- `DeckMigrationTests.test_child_deck_guard_with_object_results` — call the
  merge helper with an object-mode legacy parent and child; assert the existing
  “still has child decks” `SyncError` and no deck removal.
- `DeckFallbackTests.test_stale_old_id_with_object_results_does_not_remove_deck`
  — object-mode stale-ID revalidation leaves the renamed deck and all notes
  untouched.

Keep the existing rename-error, merge-API-error, unrelated-error, and
filtered-descendant tests unchanged; they must continue to pass.

**Verify**

- RED: the child-guard object-mode test fails before the child guard is
  normalized; the stale-ID test is a preservation control.
- GREEN: `python3 -m pytest tests/test_sync.py -k 'DeckMigration or DeckFallback' -v`
  passes, including all existing safety tests.
- Run `python3 -m pytest tests -v`; all tests pass.
- Commit: `Normalize child-deck checks without changing deletion safeguards`.

## Task 4 — Cover clean/legacy sync flow and update the real-Anki regression

**Files**

- Modify: `tests/test_sync.py` — `MigrationProgressTests` around lines 1712–1766.
- Modify: `tools/anki-addon-check/sync_check.py` — real collection case 8
  around lines 318–330; retain cases 9–10 as merge/fallback regressions.

**What changes**

- Add object-mode sync-level tests using the existing `_run_with_events()`
  helper and standard routes:
  - `test_clean_sync_with_object_results_matches_tuple_flow` compares the
    object-mode result and progress behavior with the tuple-mode control and
    asserts that `PHASE_MIGRATION` is absent.
  - `test_legacy_sync_with_object_results_emits_migration_label` verifies that
    a legacy object-mode collection emits the existing migration label and
    completes without the unpacking error.
- In real collection case 8, assert `sync.has_legacy_data(col8)` is true before
  calling `sync.migrate_decks(col8)`, then retain the existing rename,
  note-preservation, and card-placement assertions. Cases 9 and 10 continue to
  exercise real target-collision merge and approved fallback behavior.
- Divergence recorded for this task: the real-check `two_phase_opener` returns
  404 for `/api/anki-sync/archived`, matching `_standard_routes()` and the
  existing old-server fallback. This keeps the pre-existing archive phase from
  failing the regression harness before case 8; it does not change sync code.

**Verify**

- RED: the pre-fix object-mode failure is already recorded in `research.md`;
  this task adds characterization coverage, not a new production fix. The new
  sync tests must pass with Tasks 1–3.
- GREEN: `python3 -m pytest tests/test_sync.py -k 'MigrationProgress' -v`
  passes, including the existing clean/legacy progress tests.
- Run the real collection check with an official wheel; require exit 0 and
  `ALL OK` when available. If the runtime cannot be installed, record that
  check as pending rather than passing.
- Commit: `Cover DeckNameId compatibility in sync and real-Anki checks`.

## Task 5 — Run the verification ladder and record validation

**Files**

- Create: `docs/sdlc/2026-12-30-deck-name-id-compat/validation.md` (draft).
- Update this plan's `Done vs plan` section with actual results and any
  divergences.

**What changes**

- Run `python3 -m pytest tests -v`; require exit 0 and all tests passing.
- Run `bash build.sh`; require exit 0 and a valid
  `dist/genau-academy-sync.ankiaddon` containing the updated `sync.py` at the
  package root. Confirm no manifest/version change was made.
- Run `tools/anki-addon-check/sync_check.py` in separate temporary virtual
  environments using official wheels for **2.1.50, 26.8, 26.8.1, 26.9,
  26.9.1, 26.9.2, 26.9.3, 26.9.4, 26.9.5, and 26.11**. Require exit 0/`ALL OK`
  for each available runtime; record any unavailable version as pending. Do
  not reuse one environment across Anki versions.
- Perform the manual throwaway-collection Anki smoke test: legacy sync shows
  migration progress and completes; clean sync shows no migration label;
  rename/merge, filtered-descendant, stale-ID, and archive behavior remain
  intact. Record it as pending if not performed.
- Map AC1–AC6 to concrete evidence and complete the security checklist in
  `validation.md`. Do not bump `human_version` or publish a release.

**Verify**

- The validation document contains actual commands/results, distinguishes
  automated real-backend checks from the manual smoke test, and never marks
  an unrun check as passed.
- Commit: `Record DeckNameId compatibility validation`.

## AC coverage

| Acceptance criterion | Tasks |
|---|---|
| AC1 — object results do not cause unpacking errors | 1, 4, 5 |
| AC2 — tuple results remain compatible | 1, 5 |
| AC3 — filtered-descendant and child-deck consumers preserve protections | 2, 3, 5 |
| AC4 — migration/data/archive behavior and deletion restrictions preserved | 2, 3, 4, 5 |
| AC5 — clean sync has no migration label and unchanged notes/audio flow | 4, 5 |
| AC6 — unit/package/real-Anki evidence recorded or pending | 5 |

## What this could break

1. **Shared normalization could hide real API failures.** The helper must not
   catch broad exceptions; malformed entries and deck API errors must surface
   through the existing sync error path without triggering deletion.
2. **Fixing only legacy detection is insufficient.** The filtered-descendant
   and child-deck guards have separate enumeration calls and need their own
   object-mode tests (Tasks 2–3).
3. **The fake can diverge from native protobuf behavior.** The opt-in fake is
   only a regression double; Task 4/5 real collection checks are required for
   native evidence.
4. **Normalization could weaken destructive safeguards.** Existing stale-ID,
   filtered-deck, target/unrelated-deck, and approved fallback tests must stay
   unchanged and pass; no new deletion path is authorized.
5. **Clean sync progress or audio behavior could change.** Task 4 compares
   object-mode and tuple-mode sync flow and checks that no migration label is
   emitted for clean collections.
6. **Packaging or release metadata could drift.** Task 5 inspects the built
   package and confirms `manifest.json` and `human_version` are unchanged.

## Riskiest step

**Task 3** is the riskiest because the child-deck guard and fallback
revalidation are the last barriers before destructive deck removal. It is
isolated after the shared-normalizer tests and must retain the existing
stale-ID/filtered-deck safety tests plus real collection case 10.

## Deliberate non-choices

- No version sniffing, private backend calls, raw SQLite, or new dependencies.
- No raising the Anki minimum version and no removal of tuple compatibility.
- No changes to server APIs, configuration, dialogs, note shape, archive
  semantics, `manifest.json`, `human_version`, build script, CI, or release.
- No filtered-deck migration guesswork and no new destructive fallback.
- No claim that fake tests or research probes are post-fix real-Anki validation.

## Verification plan

1. Targeted RED-GREEN tests for Tasks 1–4, followed by the full unit suite.
2. `python3 -m pytest tests -v` — exit 0/all passing.
3. `bash build.sh` — exit 0 and a valid `.ankiaddon` with the fix included.
4. Real-Anki `tools/anki-addon-check/sync_check.py` across the temporary-wheel
   matrix in Task 5 — exit 0/`ALL OK` where available; otherwise explicitly
   pending.
5. Manual throwaway-collection Anki smoke test — record actual evidence or
   leave pending in `validation.md`.
6. Map AC1–AC6 and the security checklist to evidence in `validation.md`.

## Done vs plan

- **Task 1 — implemented as planned (`8483f89`).** Added the non-iterable
  fake `DeckNameId`, opt-in object results, the dual-shape normalizer, and
  legacy-detection coverage. RED: 3 new tests failed with the expected missing
  helper/unpacking errors. GREEN: 10 targeted tests and 212 full-suite tests.
- **Task 2 — implemented as planned (`be7533d`).** Normalized filtered
  descendant enumeration without changing rename/merge/fallback logic. RED:
  2 object-mode protection tests failed. GREEN: 15 targeted tests and 214
  full-suite tests.
- **Task 3 — implemented as planned (`03973b7`).** Normalized the child-deck
  guard and added the stale-ID preservation control. RED: the child-guard test
  failed with the expected unpacking error; the stale-ID control remained
  green. GREEN: 17 targeted tests and 216 full-suite tests.
- **Task 4 — implemented with one recorded harness divergence (`45b3ad4`).**
  Added clean/legacy object-mode sync comparisons and the real-Anki case 8
  legacy-detection assertion. The real-check opener now returns 404 for the
  existing archived endpoint, matching the unit-test routes; no sync behavior
  changed for that divergence. GREEN: 6 targeted tests, 218 full-suite tests,
  and `ALL OK` on official Anki 26.11.
- **Task 5 — verification recorded (`validation.md`, this commit).** The
  development requirements installed cleanly, the final unit suite passed 218
  tests, and the package build passed with six root files,
  `human_version: 1.6.1`, `min_point_version: 50`, and the normalizer present.
  All ten separate official-wheel real-Anki checks exited 0 with `ALL OK`.
  Acceptance criteria and the security checklist are mapped in `validation.md`.
  The interactive manual smoke test remains **Pending**, so the validation
  document stays `Status: draft` and no release was made.
