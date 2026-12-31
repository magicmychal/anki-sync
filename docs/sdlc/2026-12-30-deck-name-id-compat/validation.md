# Validation: DeckNameId compatibility during sync

Status: draft

From: `plan.md`, `spec.md`, and `research.md` (all approved)  
Branch: `fix/deck-name-id-compat`

## Verification ladder

### 1. Development dependencies and unit tests

- `python3 -m pip install -r requirements-dev.txt` — **exit 0**. All
  requirements were already satisfied; no dependency was added.
- `python3 -m pytest tests -v` — **exit 0**:
  `218 passed in 0.17s`.
- Targeted RED/GREEN evidence from the implementation tasks:

| Task | RED evidence | GREEN evidence |
|---|---|---|
| 1 | 3 new tests failed with the expected missing helper/unpacking errors | 10 targeted tests passed; full suite: 212 passed |
| 2 | 2 object-mode protection tests failed with the expected unpacking error | 15 targeted tests passed; full suite: 214 passed |
| 3 | Child-deck object-mode test failed with the expected unpacking error; stale-ID control stayed green | 17 targeted tests passed; full suite: 216 passed |
| 4 | Pre-fix real-Anki negative control is recorded in `research.md` | 6 migration-progress tests passed; full suite: 218 passed |

### 2. Package build

- `bash build.sh` — **exit 0**:
  `built dist/genau-academy-sync.ankiaddon`.
- `unzip -l dist/genau-academy-sync.ankiaddon` — **exit 0**. The package has
  six root files: `README.md`, `__init__.py`, `config.json`, `dialog.py`,
  `manifest.json`, and `sync.py`.
- The packaged `sync.py` contains `def _deck_name_id_pairs(entries):`.
- The packaged manifest remains:
  `human_version: 1.6.1` and `min_point_version: 50`.
- No manifest, build-script, CI, config, dialog, or entry-point file was
  changed by this fix.

### 3. Real-Anki automated regression

Each row used a separate temporary virtual environment under
`/tmp/anki-decknameid-research/` with the official Anki wheel, then ran:

```sh
/tmp/anki-decknameid-research/venv-<version>/bin/python \
  tools/anki-addon-check/sync_check.py
```

The package version was independently queried with
`importlib.metadata.version("anki")`. Every run exited 0 and printed
`ALL OK`; logs are retained as `/tmp/anki-decknameid-research/postfix-<version>.log`.

| Requested version | Installed package version | Exit | Result |
|---|---|---:|---|
| 2.1.50 | 2.1.50 | 0 | `ALL OK` |
| 26.8 | 26.8 | 0 | `ALL OK` |
| 26.8.1 | 26.8.1 | 0 | `ALL OK` |
| 26.9 | 26.9 | 0 | `ALL OK` |
| 26.9.1 | 26.9.1 | 0 | `ALL OK` |
| 26.9.2 | 26.9.2 | 0 | `ALL OK` |
| 26.9.3 | 26.9.3 | 0 | `ALL OK` |
| 26.9.4 | 26.09.4 | 0 | `ALL OK` |
| 26.9.5 | 26.09.5 | 0 | `ALL OK` |
| 26.11 | 26.11 | 0 | `ALL OK` |

The real collection check covers card placement, re-sync, `.apkg`-style dedup,
notetype upgrade, notes-first audio, interrupted audio recovery, legacy deck
rename, target-collision merge, approved fallback, and legacy media migration.
Case 8 now explicitly asserts `sync.has_legacy_data(col8)` before migration.

### 4. Recorded harness divergence

The first post-fix 26.11 real-check run stopped in case 6 because the local
mock opener did not handle the already-implemented `/api/anki-sync/archived`
request:

```text
FAIL: unexpected url 'https://app.example.com/api/anki-sync/archived?offset=0&limit=200'
```

Task 4 records and fixes only the test harness: it returns the same 404 for
that endpoint as the unit-test `_standard_routes()`, preserving the existing
old-server fallback. The 26.11 check and then the complete matrix above were
rerun successfully. No production sync behavior was changed for this harness
adjustment.

### 5. Manual Anki smoke test

**Pending — not performed.** `/Applications/Anki.app` is present, but no
interactive GUI installation, restart, add-on configuration, token/server
setup, or manual sync was performed. The automated backend checks above are
not a substitute for this manual smoke test.

Required manual coverage remains: install the `.ankiaddon` in a throwaway
collection, restart Anki, verify the Tools menu and configuration, run legacy
and clean syncs, and inspect migration progress, notes/cards, rename/merge,
filtered-descendant/stale-ID protections, and archive behavior.

## Acceptance criteria

| Criterion | Verdict | Evidence |
|---|---|---|
| AC1 — non-iterable `DeckNameId` objects | **Pass (automated)** | Object-mode legacy detection/migration tests; real-Anki cases 8–10 on every listed wheel. |
| AC2 — tuple compatibility | **Pass** | Existing tuple controls plus mixed/empty normalizer tests; full 218-test suite. |
| AC3 — all enumeration consumers and protections | **Pass (automated)** | Object-mode filtered-descendant, child-guard, fallback, and stale-ID tests; real-Anki cases 8–10. |
| AC4 — migration/data/archive behavior and deletion restrictions | **Pass (automated)** | Real-Anki cases 8–11 across the matrix; existing migration/archive unit tests remain green. No new deletion path was added. |
| AC5 — clean sync flow | **Pass (automated)** | Clean object-mode result and progress events equal the tuple control; no `PHASE_MIGRATION` label. |
| AC6 — unit/package/real-Anki evidence | **Pass** | 218 unit tests, valid package with unchanged version metadata, and the ten-version real-Anki matrix above. |

The manual GUI smoke test is separate and remains **Pending**; it is not
included in any Pass verdict above.

## Security checklist

| Check | Verdict | Evidence |
|---|---|---|
| No secrets in the diff | **Pass** | Reviewed `git diff origin/main` for the changed code, tests, and SDLC documents; no credentials or private URLs were added. Example/test URLs only. |
| Config changes contain no real tokens | **Pass** | `config.json` is unchanged; the protected-file diff is empty. |
| New config values documented | **N/A** | No config values were added. |
| Bearer token never logged | **Pass (unchanged)** | No token-handling or logging code was changed; `dialog.py` is unchanged. |
| Token excluded from error messages | **Pass (unchanged)** | No token or error-handling code was changed. |
| Token stored only in add-on config | **Pass (unchanged)** | No config/storage code or files were changed. |
| HTTPS enforcement preserved | **Pass (unchanged)** | No network code was changed; no HTTP URL or transport change was added. |
| Server response validation preserved | **Pass (unchanged)** | No response-parsing code was changed; existing unit and real-collection checks remain green. |
| No SSL verification bypass | **Pass** | Diff scan found no added `verify=False`, `CERT_NONE`, or unverified SSL context. |
| No unapproved Python dependency | **Pass** | No dependency manifest changed; only the existing development requirements were installed. |
| New dependency compatibility/license | **N/A** | No new dependency was introduced. |
| Public/documented Anki APIs only | **Pass** | The fix reads public `DeckNameId.name`/`DeckNameId.id` from `col.decks.all_names_and_ids()`; no private module or raw SQL was added. |
| Collection mutations use safe existing paths | **Pass** | No new mutation path was added; filtered-descendant, stale-ID, and fallback safeguards remain covered by tests and real cases 8–10. |
| Background threading/progress APIs unchanged | **N/A** | No threading or progress implementation was changed. |

## Verdict

**Automated validation: PASS.** Unit tests, packaging, and the real-Anki
backend regression pass across Anki 2.1.50 and all listed 26.08, 26.09, and
26.11 patch versions.

**Full sign-off: PENDING.** The interactive real-Anki smoke test has not been
performed. This document remains `Status: draft`; no release or version bump
was made.
