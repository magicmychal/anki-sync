# Research: Manual Anki suspension archive/restore

Status: approved

From: approved `spec.md` (2026-12-31). Each ADR resolves one open technical
question. Repository observations below were read in this session; external
API claims link to pages or source files actually opened during research.

## ADR-1: Read suspension from `Card.queue`

**Context:** The add-on must determine whether any card of a note is
suspended while remaining importable outside Anki and compatible with Anki
2.1.50+. It must not use private backend modules or add a dependency.

**Options:**

1. **Read `card.queue` and compare it with a local `SUSPENDED_QUEUE = -1`
   constant.** The public `Card` API exposes `queue`;
   [Anki 2.1.50 `cards.py`](https://raw.githubusercontent.com/ankitects/anki/2.1.50/pylib/anki/cards.py)
   documents `-1=suspended`, and
   [Anki 2.1.50 `consts.py`](https://raw.githubusercontent.com/ankitects/anki/2.1.50/pylib/anki/consts.py)
   defines `QUEUE_TYPE_SUSPENDED = CardQueue(-1)`. The current API reference
   also lists [`Card.queue`](https://dev-docs.ankiweb.net/en/latest/autoapi/anki/cards/index.html).
   This is stdlib-only, works with the fake collection, and needs no Anki import
   at module load. **Chosen.**
2. **Import `QUEUE_TYPE_SUSPENDED` from `anki.consts`.** This avoids a numeric
   literal but adds an Anki import and an outside-Anki fallback solely for
   tests. The same value is already confirmed by the 2.1.50 source above, so
   the extra compatibility branch is not justified.
3. **Read a `card.suspended` boolean.** The
   [public `Card` reference](https://dev-docs.ankiweb.net/en/latest/autoapi/anki/cards/index.html)
   exposes `queue`, not this boolean. A fake-only attribute would not prove
   real-Anki compatibility.
4. **Find suspended cards with a collection search.** This could avoid reading
   each card but adds query/fake complexity and another collection operation;
   direct public card inspection is simpler for the existing note loop.

**Decision:** Option 1 — use `card.queue` with a named local constant whose
value is `-1`, and model `queue` in `FakeCard`. Keep the existing public
`col.sched.suspend_cards()` / `unsuspend_cards()` APIs for mutations
([scheduler reference](https://dev-docs.ankiweb.net/en/latest/autoapi/anki/scheduler/base/index.html)).

**Consequences:** Tests must cover new, review, buried, and suspended queue
values; a boolean-only fake would hide real-API regressions. No new package,
license, or bundled Anki code is introduced; the referenced Anki source is not
vendored.

## ADR-2: Track manual transitions with an internal state tag

**Context:** The owner chose a tag to distinguish manual transitions from
add-on-driven changes. The existing `ga_arch_suspended` tag records why the
add-on suspended a note, but cannot by itself represent the last observed
card state. Also, `unsuspend_restored()` currently treats any `ga_…` tag other
than `ga_arch_suspended` as an entry id (`sync.py`), so a new `ga_…` internal
tag would break entry-id extraction.

**Options:**

1. **Reuse only `ga_arch_suspended`.** This is the smallest change, but it
   cannot distinguish a stale add-on suspension from a new manual suspension,
   and can cause incorrect restore/archive decisions. **Rejected.**
2. **Add `ga-sync-suspended` as the last-observed-state tag, while retaining
   `ga_arch_suspended` for app-archive tracking.** The hyphen after `ga` keeps
   this internal tag out of the existing `ga_` entry-id parser. Note tags are
   public and persist through `col.update_note()`; see Anki 2.1.50
   [`Note.tags`](https://raw.githubusercontent.com/ankitects/anki/2.1.50/pylib/anki/notes.py),
   the [tag manager API](https://dev-docs.ankiweb.net/en/latest/autoapi/anki/tags/index.html),
   and the [add-on note update guide](https://docs.ankiweb.net/addons/the-anki-module).
   **Chosen.**
3. **Use separate `ga-sync-active` and `ga-sync-suspended` tags.** This makes
   the unknown/initial state explicit but adds another visible tag and more
   migration/state cleanup than a present/absent marker. **Deferred.**
4. **Use browser hooks or an event log.** This could observe user actions
   directly but expands the change into UI hooks and broader Anki integration;
   it is not needed for the requested sync-time behavior. **Rejected for this
   change.**

**Decision:** Option 2. At the start of the archive phase, capture for each
note:

- `previous_suspended`: whether `ga-sync-suspended` was present at the end of
  the previous sync; for upgrade compatibility, an existing
  `ga_arch_suspended` tag with no new state tag counts as `True`;
- `current_suspended`: whether any card has `queue == -1` now;
- `has_cards`: whether the note has at least one card.

`previous_suspended && !current_suspended && has_cards` is a restore
candidate; `!previous_suspended && current_suspended` is an archive candidate.
When both tags are absent on the first run, absence means unknown/active: a
currently suspended note is an archive candidate, while an unsuspended note
initializes without a restore request. After successful reverse operations or
ordinary add-on-driven mutations, set
or clear `ga-sync-suspended` to match the final card state. If a reverse request
fails, leave the previous tag unchanged so the same transition is retried.
Notes with no cards are skipped. The entry `ga_<id>`/`lls_<id>` tags and guid
remain unchanged.

**Consequences:** This adds one internal, user-visible tag and requires careful
initialization and update tests. If a manual action leaves exactly the same
observable card state as the previous sync, sync-time polling cannot detect
that it happened; that limitation must be documented rather than hidden. A
failed request must not be acknowledged by advancing the state tag.

## ADR-3: Use set id first, set-named deck as fallback

**Context:** Reverse operations must distinguish global entries from
personal-set entries. The owner asked whether the set name is the mapping.
Repository evidence shows that set decks are named
`genau.academy::<Language>::<sanitized set name>` by the app's
`setDeckNameFor()`, but set names are user-renameable. The add-on already
receives a stable set id in `pull_sets()` and passes it through `_pull_set_once()`
to `_write_note()` (`sync.py`). The public deck API exposes
[`col.decks.name(did)`](https://dev-docs.ankiweb.net/en/latest/autoapi/anki/decks/index.html)
for the fallback lookup.

**Options:**

1. **Use only the set-named deck.** This matches the current deck layout and
   works for many existing notes, but a renamed deck or duplicate/renamed set
   can select the wrong server operation. **Rejected as the sole mechanism.**
2. **Use the existing set id from the current sync as primary identity, with
   the set-named deck as a fallback for notes not present in the active
   payload.** This uses stable identity where available and supports archived
   entries that are absent from the active glossary pull. **Chosen.**
3. **Add a permanent set-scope tag to every note.** This would be self-contained
   but changes the note tag shape and requires migration/parity work; it is not
   necessary if the existing sync context and deck fallback can resolve scope.
   **Deferred unless research/implementation tests show it is required.**
4. **Infer scope from the guid.** The guid is a hash of the scope and word
   (`note_guid()` in `sync.py`), so it cannot be reversed to recover a set id.
   **Not viable.**

**Decision:** Option 2. Build the set id/deck mapping from `pull_sets()` and the
per-set payload. Use card deck names only as a fallback. A note is treated as
global only when its global scope is known; an unresolved note is skipped and
reported, never guessed to be global or assigned to a different set. Legacy and
renamed-deck cases need explicit tests.

**Consequences:** The implementation must carry scope through the reverse
scan and handle notes whose set is no longer sync-enabled. If those cases cannot
be resolved safely, they remain skipped with a visible failure rather than
causing cross-scope mutations.

## ADR-4: Extend the archived endpoint with a batched write contract

**Context:** Browser archive/restore routes use `apiRoute` session
authentication, while the add-on has only its bearer token. The server's
`tokenRoute` already supports explicit POST JSON handlers, and Next.js route
handlers support POST
([Next.js route-handler reference](https://nextjs.org/docs/app/building-your-application/routing/route-handlers)).
The add-on needs a compatible contract for both global and set entries,
including partial failures.

**Options:**

1. **Extend `POST /api/anki-sync/archived` with batched operations.** This
   reuses the existing token-authenticated route and leaves its GET response
   unchanged. A valid request can contain:
   ```json
   {"operations": [
     {"entryId": "w1", "setId": null, "action": "archive"},
     {"entryId": "w2", "setId": "s1", "action": "restore"}
   ]}
   ```
   A valid batch returns HTTP 200 with per-entry `results` containing
   `entryId`, `setId`, `ok`, and an optional public error. Malformed requests
   use the existing validation error contract. **Chosen as the proposed
   cross-repo contract.**
2. **Create a separate `POST /api/anki-sync/archive` batch route.** This is
   also viable and gives old servers a clean 404 fallback, but adds another
   route to maintain and another naming concept beside `archived`. **Viable
   alternative.**
3. **Call the existing browser archive/restore routes with the bearer token.**
   Those handlers require a browser session; adding a token fallback would
   change their authentication surface and is not acceptable. **Rejected.**
4. **Use one token-authenticated POST per entry.** This simplifies server
   error handling but increases requests and progress bookkeeping for a large
   collection. **Viable but less fit for batch sync.**

**Decision:** Option 1, subject to the server repo approving its own spec and
research. The add-on should deduplicate operations, cap batches at 200, forward
the existing addon-version header without applying a new release gate, and
treat 404 **or 405** from an old server as “reverse operation unavailable.”
Per-entry failures must be retried safely and never included in logs as token
material.

**Consequences:** The server must implement ordered, idempotent operations and
per-entry results; the add-on must handle partial success and old-server 404/405.
This is a cross-repo contract, not authorization to change the server without
its own approved SDLC artifacts.

## ADR-5: Detect manual candidates before applying the archived payload

**Context:** Current `sync_all()` order is notes → `apply_archive_signal()` →
`unsuspend_restored()` → audio. If a user manually unsuspends an archived
note, the first archive function can suspend it again before a reverse restore
is sent. Sending restore afterward can therefore leave Anki and the app in the
wrong state. The existing background collection task remains serialized; see
Anki's [background operations guide](https://docs.ankiweb.net/addons/background-ops).

**Options:**

1. **Keep the current order and send reverse operations afterward.** This is
   small but allows the archived payload to undo the manual action in the same
   or next sync. **Rejected.**
2. **Detect manual candidates before archive application, exclude their entry
   scopes from that run's archive/restore application, process reverse
   operations, then apply the remaining archived payload and update tags from
   final state/results.** This preserves the manual action while retaining
   existing behavior for all other notes. **Chosen.**
3. **Apply the archived payload first, then reverse operations and fetch the
   archived endpoint again.** This adds another request and still has a race
   window; it is more complex without a correctness benefit. **Rejected.**
4. **Add a server-side operation log/timestamp ordering system.** This could
   provide stronger distributed ordering but requires new persistence and
   cross-repo design beyond this home-server change. **Deferred.**

**Decision:** Option 2. Candidate detection uses ADR-2's state tag and ADR-3's
scope mapping. Candidate entry scopes are excluded from both
`apply_archive_signal()` and `unsuspend_restored()` for that run until their
reverse result is known. Successful operations update the internal state and
existing archive tag; failed operations remain candidates for retry. All other
notes continue through the existing archive phase and audio flow.

**Consequences:** The implementation needs scoped exclusion, result-aware tag
updates, counter-based reverse progress, and regression tests for a manual
restore with a stale archived payload. The same-final-state polling limitation
recorded in ADR-2 remains explicit.

## Spec impact

No acceptance criterion is weakened by these ADRs. ADR-4 is a proposed
cross-repo contract and must be approved in the server repo's own spec/research
before implementation. If the owner does not accept the ADR-2 polling
limitation, the spec must be corrected and the design revisited before planning.
