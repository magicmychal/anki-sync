# Spec: Support current Anki deck-enumeration results during sync

From: `intent.md` (2026-12-30, approved) · Status: approved

## Acceptance criteria

Each criterion is independently checkable; validate-change walks this list
with Pass/Fail and evidence.

- AC1 — **Given** Anki returns non-iterable `DeckNameId` objects from deck
  enumeration, **When** legacy-data detection or deck migration runs, **Then**
  the add-on reads each deck's name and ID without an unpacking error and
  identifies the same legacy decks.
- AC2 — **Given** deck enumeration returns the older `(name, id)` tuple shape,
  **When** the same detection and migration paths run, **Then** they continue
  to work without changing their results.
- AC3 — **Given** filtered-descendant and child-deck checks also consume deck
  enumeration, **When** object-shaped results are returned, **Then** every
  consumer handles them and filtered/stale-deck protections remain intact.
- AC4 — **Given** a collection contains legacy decks on a target Anki version,
  **When** sync performs migration, **Then** rename/merge/fallback behavior,
  notes/cards/media, and archive semantics are preserved; no new deletion path
  is introduced.
- AC5 — **Given** no legacy data exists, **When** sync starts, **Then** no
  migration label is emitted and the existing notes/audio flow is unchanged.
- AC6 — **Given** the fix and its regression tests are complete, **When** the
  unit suite and package build run, **Then** they pass and the package contains
  the fix; real-Anki evidence for 26.08, 26.09, and 26.11 is recorded or
  explicitly marked pending.

## Technical requirements

Mapped to exact existing files.

- Normalize deck-enumeration results into name/ID pairs at every consumer in
  `sync.py`: legacy-deck detection, filtered-descendant checks, and child-deck
  checks. Support the verified object shape and retain tuple compatibility if
  required by the target-version research. Do not import private Anki modules.
- Add regression coverage in `tests/test_sync.py` for a non-iterable
  `DeckNameId`-like object, tuple results, empty results, and all affected
  deck-enumeration consumers. Preserve the existing fake collection behavior.
- Add or update a real-collection regression in
  `tools/anki-addon-check/sync_check.py` for legacy deck detection/migration on
  the available Anki runtime; record unavailable-version checks honestly.
- Leave `__init__.py`, `dialog.py`, `config.json`, `build.sh`, and
  `.github/workflows/ci.yml` unchanged unless a test demonstrates a separate
  rendering or packaging gap.
- Do not change `manifest.json` `min_point_version` or `human_version` in this
  fix. A later release requires an explicit owner request.

## API changes

- Server endpoints: **none**.
- Anki APIs: continue using `col.decks.all_names_and_ids()` and the existing
  public deck/card/collection APIs. No new server request or response shape.

## Config changes

- None. `config.json` and `dialog.py` are unchanged.

## Anki specifics

- Compatibility target: Anki **26.08, 26.09, and 26.11**, including patches.
  The manifest's existing `min_point_version: 50` remains unchanged by this
  spec.
- Sync remains in the existing background task with progress updates marshalled
  through the existing main-thread task-manager path; no threading changes.
- Research must verify the exact public `DeckNameId` attributes and return
  shapes for each target line before implementation.

## Build and packaging impact

- `build.sh` and CI packaging rules are unchanged. The modified `sync.py` is
  included in `dist/genau-academy-sync.ankiaddon`; tests and tools remain
  excluded as they are today.
- No `manifest.json` version bump or release is part of this spec.

## Security considerations

- Bearer-token handling, HTTPS enforcement, and server response validation are
  unchanged. No secrets or tokens may be added to code, tests, logs, or error
  messages.
- Deck-enumeration compatibility must not bypass the existing entry-ID
  sanitization, filtered-deck protections, stale-ID revalidation, or
  destructive-fallback restrictions.

## Edge cases

- Empty deck enumeration returns no legacy decks and emits no migration label.
- Mixed or legacy tuple-shaped enumeration results remain readable where the
  target research requires backward compatibility.
- Filtered descendants and stale deck IDs are never removed by guesswork.
- Deck API failures surface through the existing sync error path and do not
  trigger deletion outside the approved fallback.

## Flagged concerns

- The requested 26.08/26.09/26.11 target does not by itself prove compatibility
  with the manifest's older 2.1.50 floor. Preserve tuple compatibility where
  required and record real-version evidence rather than claiming it.
- No Anki runtime was available during the earlier migration validation; this
  fix must not mark real-Anki checks as passed without executing them.

## Open technical questions

1. What are the exact `DeckNameId` attributes and enumeration return shapes in
   Anki 26.08, 26.09, and 26.11, verified from official source/documentation?
2. Do any target or existing-supported versions still return plain tuples, and
   is tuple compatibility therefore required?
3. Can real-Anki regression checks be run for all three target lines, or must
   they remain explicitly pending?

## Traceability

- Error and deck enumeration problem → AC1–AC3 and `sync.py` requirements.
- Target versions and no-data-loss outcome → AC1, AC4, AC6 and Anki specifics.
- Existing behavior/no-new-deletion constraint → AC3–AC5 and security/edge
  cases.
- Tests and package verification → AC2, AC6 and technical/build requirements.
- Server/UI/config/version/release exclusions → API, config, and build sections.
