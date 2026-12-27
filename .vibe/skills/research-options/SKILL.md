---
name: research-options
description: Resolves a spec's open technical questions with real web research and writes research.md containing one ADR per decision. Use when a spec has open technical questions, when picking a library, tool, or approach, or when the user asks "what are our options", "compare X vs Y", "which library should we use", "is X still maintained". Triggers on "research this", "what should we use for X".
user-invocable: true
---

# Research Options

Stage 2b of the SDLC chain: approved `spec.md` with open questions →
`research.md` (one ADR per decision).

**Announce at start:** "I'm using the research-options skill to resolve the
spec's open technical questions."

## Entry gate — absolute

1. Open `docs/sdlc/<folder>/spec.md`.
2. No file or no literal `Status: approved` → stop and tell the human what
   to approve first.
3. No "Open technical questions" in the spec → this skill has nothing to
   do; go straight to plan-implementation.

## Research with real searches

Never answer a library or tooling claim from memory — versions, maintenance
status, licenses, and APIs drift. Every factual claim in research.md must
carry a source link you actually opened and checked in this session.

For each open question from the spec:

1. Restate the question and what the spec constrains.
2. Run real web searches (documentation pages, release notes/changelogs,
   repository activity, issue trackers). Open the promising results; do not
   cite a search-result snippet as a source.
3. Identify 2–4 viable options. Fewer than 2 is not a comparison; more than
   4 is ceremony.

## Compare each option on

- **Maintenance activity** — recent releases, open-issue health, who
  maintains it (with dates and links).
- **Fit with our stack** — Python 3.9+ (Anki's bundled Python), PyQt
  (Anki's GUI toolkit), `urllib`/`requests` for HTTP, no external
  dependencies beyond what Anki ships. Anything requiring a separate
  install is flagged in bold and chosen only if the human explicitly
  accepts it.
- **Complexity** — what it adds to the .ankiaddon package size, the
  config surface, the code.
- **License** — checked, not assumed. Must be compatible with bundling
  inside an Anki add-on.
- **Anki compatibility** — works with Anki 2.1.50+, uses only public
  Anki APIs (no private/undocumented modules).

Prefer boring, well-maintained choices. A maintained small library beats a
clever abandoned one; "we can implement it ourselves in 30 lines" is a
legitimate option.

## Write research.md

One ADR per decision, in `docs/sdlc/<folder>/research.md`:

```markdown
## ADR-N: <decision title>

**Context:** <the question, the constraints that matter>

**Options:**
1. <option> — maintenance / fit / complexity / license / footprint, with
   a checked source link on every claim
2. ...

**Decision:** <chosen option> — because <reason>.

**Consequences:** <what we now depend on, must maintain, or gave up>.
```

If research shows a spec requirement is wrong (an API does not exist, a
license blocks it), say so in the ADR — the spec gets corrected through the
human, not silently.

Set `Status: draft` at the top of research.md, commit it, and present each
decision briefly with its main trade-off. Wait for the human's corrections,
then ask them to set `Status: approved` (in research.md, and in spec.md if
the spec changed).

## Handoff

Next skill: **plan-implementation**. It may start only after spec.md (and
research.md, when it exists) read `Status: approved`.
