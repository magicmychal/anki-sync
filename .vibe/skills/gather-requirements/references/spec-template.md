# Spec: <one-line title>

From: `intent.md` (YYYY-MM-DD) · Status: draft

## Acceptance criteria

Each criterion is independently checkable; validate-change walks this list
with Pass/Fail and evidence.

- AC1 — **Given** <starting state> **When** <action> **Then** <observable result>
- AC2 — ...

## Technical requirements

Mapped to exact existing files. Format: requirement → file(s).

- <What must be true> — `__init__.py`, `sync.py`
- ...

## API changes

- Server endpoints: <method /path, request/response shape> or "none"
- Anki APIs: <collection/note/card/model/gui APIs used> or "none"

## Config changes

- <config.json key> — what it does, default value, how the config dialog
  (`dialog.py`) exposes it. Or "none".

## Anki specifics

- Which Anki APIs are used, minimum Anki version (manifest.json
  `min_point_version`), threading model (background sync via QThread /
  QTimer), progress dialog behavior.

## Build and packaging impact

- `build.sh` changes (files included/excluded from the .ankiaddon zip),
  `manifest.json` `human_version` bump, new files added to the package.
  Or "none".

## Security considerations

- Bearer token handling (never logged, never in error messages), HTTPS
  enforcement, server response validation, no secrets in committed files.

## Edge cases

- <Input or state the implementation must survive> — expected behavior.

## Flagged concerns

- <Requirement that conflicts with a constraint / intent and cannot be
  met as asked> — reason, and the proposed resolution. Empty if none.

## Open technical questions

1. <Question needing a decision or research> — feeds research-options.
