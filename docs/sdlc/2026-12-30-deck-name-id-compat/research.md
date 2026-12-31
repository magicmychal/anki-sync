# Research: DeckNameId compatibility for Anki sync

Status: approved

From: `spec.md` (2026-12-30, approved) · One ADR per open technical question.
Every external API/version claim below links to a source opened and checked in
this session. Local probe results are identified separately from sourced facts.

## Evidence summary

### Official public API and source

Anki's public developer documentation declares
`DeckManager.all_names_and_ids(...) -> Sequence[DeckNameId]`:
https://dev-docs.ankiweb.net/en/latest/autoapi/anki/decks/index.html

The official source tags checked were:

- **2.1.50 (the manifest floor):** [`decks.py`](https://github.com/ankitects/anki/blob/2.1.50/pylib/anki/decks.py#L138-L144)
  returns the backend sequence, and [`decks.proto`](https://github.com/ankitects/anki/blob/2.1.50/proto/anki/decks.proto#L180-L183)
  defines `DeckNameId` with `int64 id` and `string name` fields.
- **26.08:** [`decks.py`](https://github.com/ankitects/anki/blob/26.08/pylib/anki/decks.py#L141-L147)
  and [`decks.proto`](https://github.com/ankitects/anki/blob/26.08/proto/anki/decks.proto#L206-L209).
- **26.09:** [`decks.py`](https://github.com/ankitects/anki/blob/26.09/pylib/anki/decks.py#L139-L146)
  and [`decks.proto`](https://github.com/ankitects/anki/blob/26.09/proto/anki/decks.proto#L206-L209).
- **26.11:** [`decks.py`](https://github.com/ankitects/anki/blob/26.11/pylib/anki/decks.py#L141-L147)
  and [`decks.proto`](https://github.com/ankitects/anki/blob/26.11/proto/anki/decks.proto#L206-L209).

The same `DeckNameId { int64 id; string name; }` schema was checked at every
listed target patch tag: 26.08, 26.08.1, 26.09, 26.09.1, 26.09.2, 26.09.3,
26.09.4, 26.09.5, and 26.11. Protobuf's Python generated-code documentation
also describes repeated message fields as sequence-like containers:
https://protobuf.dev/reference/python/python-generated/#repeated-message-fields

### Local real-backend probes

Official PyPI artifacts were opened for [2.1.50](https://pypi.org/pypi/anki/2.1.50/json),
[26.8](https://pypi.org/pypi/anki/26.8/json), [26.8.1](https://pypi.org/pypi/anki/26.8.1/json),
[26.9](https://pypi.org/pypi/anki/26.9/json), [26.9.1](https://pypi.org/pypi/anki/26.9.1/json),
[26.9.2](https://pypi.org/pypi/anki/26.9.2/json), [26.9.3](https://pypi.org/pypi/anki/26.9.3/json),
[26.9.4](https://pypi.org/pypi/anki/26.9.4/json), [26.9.5](https://pypi.org/pypi/anki/26.9.5/json),
and [26.11](https://pypi.org/pypi/anki/26.11/json). The corresponding macOS
ARM64 wheels were installed only into temporary `/tmp` virtual environments;
no project dependency or repository file was changed.

Using Python 3.14.2 on this macOS ARM64 machine, each version created a
throwaway real Anki collection and called `col.decks.all_names_and_ids()`.
Every probe produced the same result:

```text
items_type=RepeatedCompositeContainer
item_type=DeckNameId
item_iterable=False
name=Default
id=1
unpack=TypeError: cannot unpack non-iterable DeckNameId object
```

Thus the outer sequence is iterable, but each `DeckNameId` element is not;
`for name, deck_id in ...` is invalid on all probed versions. Reading
`entry.name` and `entry.id` works.

As a negative control, the existing
`tools/anki-addon-check/sync_check.py` was run against the unmodified add-on
on 2.1.50, 26.8.1, 26.9.5, and 26.11. Each run reached `sync.py:1462` and
failed with the same `TypeError`; this is evidence of the bug, **not** a
passing real-Anki validation.

## ADR-1: Normalize deck enumeration at the public-API boundary

**Context:** Open question 1 asks for the exact `DeckNameId` attributes and
return shapes in Anki 26.08, 26.09, and 26.11. The current code unpacks each
item in legacy-deck detection, filtered-descendant detection, and child-deck
checks. The spec requires all consumers to be fixed without private APIs or
new dependencies.

**Options:**

1. **Attribute-only normalization (`entry.name`, `entry.id`)**
   - *Fit/complexity:* Small stdlib-only helper; no package, config, or license
     change. Uses the public `col.decks` API.
   - *Anki compatibility:* Matches the official source and real probes at
     2.1.50 and every listed target patch.
   - *Trade-off:* Does not preserve the tuple-shaped fake/legacy input required
     by AC2 unless tuple handling is added separately.

2. **Dual-shape normalization (object attributes plus tuple fallback)**
   - *Fit/complexity:* A small helper using `getattr`/tuple handling, with no
     new dependency or private API. It adds only a few branches.
   - *Anki compatibility:* Uses the verified object shape first and retains
     the existing tuple behavior for AC2 and the test fake.
   - *Trade-off:* Slightly more code than attribute-only normalization, but it
     preserves the spec's backward-compatibility requirement.

3. **Version sniffing or catching unpack errors**
   - *Fit/complexity:* Requires version checks or exception-driven control
     flow and can hide genuine deck API failures.
   - *Anki compatibility:* Does not improve on the verified attribute shape;
     it adds maintenance surface without a demonstrated need.
   - *Trade-off:* More complexity and a greater risk of masking errors.

**Decision:** **Option 2 — dual-shape normalization.** Use `.name` and `.id`
for `DeckNameId` objects, while retaining `(name, id)` tuple handling for AC2
and the existing fake collection. Route all three enumeration consumers
through the helper.

**Consequences:** `sync.py` gains one normalization helper; no server API,
configuration, manifest, or dependency changes are needed. Regression tests
must cover object results, tuple results, mixed results, and empty results,
and must exercise legacy detection, filtered descendants, and child-deck
checks.

---

## ADR-2: Retain tuple compatibility without changing the supported floor

**Context:** Open question 2 asks whether any target or existing-supported
versions still return plain tuples and whether tuple compatibility is
therefore required. The manifest still declares `min_point_version: 50`, and
AC2 explicitly requires older tuple-shaped results to remain readable where
required.

**Options:**

1. **Object-only support and changing the fake to objects**
   - *Fit/complexity:* Smallest implementation and test change.
   - *Anki compatibility:* Matches the official 2.1.50 and target probes.
   - *Trade-off:* Violates AC2 and removes the existing tuple regression
     coverage; it also makes the fake less useful as a compatibility guard.

2. **Keep dual-shape support**
   - *Fit/complexity:* Adds a small fallback but preserves AC2 and the current
     fake without changing `min_point_version`.
   - *Anki compatibility:* The fallback is defensive; the official source and
     probes do **not** establish that supported Anki versions return tuples.
   - *Trade-off:* A little more code, with no new runtime dependency.

3. **Raise the minimum Anki version or version-gate tuple support**
   - *Fit/complexity:* Requires a manifest/release decision and version-specific
     branches.
   - *Anki compatibility:* Unnecessary because the object shape is already
     present at the current 2.1.50 floor.
   - *Trade-off:* Changes the supported product surface without need.

**Decision:** **Option 2 — keep dual-shape support.** Do not raise the minimum
version and do not claim that official supported versions return tuples. The
tuple fallback exists to satisfy AC2 and protect existing test/integration
behavior; `.name`/`.id` is the primary path.

**Consequences:** `manifest.json` remains unchanged. Tests must prove both
shapes produce identical name/ID pairs. If future owner requirements drop
tuple support, that is a separate spec change rather than a silent cleanup.

---

## ADR-3: Use temporary official wheels for real-Anki regression checks

**Context:** Open question 3 asks whether real-Anki regression checks can run
for all three target lines or must remain pending. Fake-collection tests
cannot reproduce protobuf's native `DeckNameId` behavior.

**Options:**

1. **Fake-collection tests only**
   - *Fit/complexity:* Already used by the unit suite and requires no setup.
   - *Anki compatibility:* Does not verify native backend behavior.
   - *Trade-off:* Cannot answer the reported production failure; insufficient
     as the only real-version evidence.

2. **Temporary official wheels plus real collection checks**
   - *Fit/complexity:* Install the official wheel and its declared dependencies
     in a scratch virtual environment outside the repository; run the existing
     real-collection check and focused deck-enumeration probes. No new add-on
     dependency, package bundling, or license change results.
   - *Anki compatibility:* The wheels are the official Anki runtime artifacts;
     the probes above successfully ran on 2.1.50 and every listed target
     patch.
   - *Trade-off:* Local setup and native-wheel platform requirements; results
     must be recorded per exact version and are not CI guarantees.

3. **Manual Anki GUI smoke test only**
   - *Fit/complexity:* Uses the user's actual installation and is valuable for
     UI/background-task behavior.
   - *Anki compatibility:* Can cover the exact installed build.
   - *Trade-off:* Cannot provide repeatable automated evidence on this machine
     and should not replace the real-backend regression check.

**Decision:** **Option 2 — use temporary official wheels for automated
real-backend checks**, with option 3 retained as an additional manual smoke
test if desired. The research probes have run for 2.1.50 and every listed
26.08/26.09/26.11 patch. The full add-on `sync_check.py` must be rerun after
the fix and recorded per version; it is not marked passed by this research.

**Consequences:** No change to `tools/anki-addon-check/requirements.txt` or
the add-on's runtime dependencies is required for this research. Validation
must distinguish (a) real-backend probes that ran, (b) post-fix full checks
that pass, and (c) any manual GUI smoke test still pending.

## Spec impact

No spec correction is required. AC2 is retained as a defensive compatibility
requirement, while the research clarifies that official 2.1.50 and target
releases use `DeckNameId` objects. Real-Anki verification is feasible; only
the post-fix full regression runs remain pending.
