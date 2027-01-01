# Intent: Propagate manual Anki suspension to the app archive

Author: Michal Pawlicki · Date: 2026-12-31 · Status: approved

## Problem

Users can manually suspend cards in Anki to stop reviewing them, but the
corresponding glossary entry remains active in the app. The existing archive
flow only travels from the app to Anki: it suspends cards when an entry is
archived in the app. A manual Anki suspension therefore does not remove the
entry from the app's active glossary, and manually unsuspending a card does
not restore an entry that is archived in the app.

## Proposed outcome

After this change, the next Anki sync propagates manual card suspension state
for both global glossary entries and personal-set entries:

- If any card belonging to a synced note is suspended in Anki, the
  corresponding entry is archived in the app.
- If all cards belonging to the note are unsuspended, the corresponding entry
  is restored in the app, including when it was already archived in the app.
- The note remains in Anki; this flow does not delete notes or cards.
- Existing app-to-Anki archive and restore behavior continues to work, with
  the explicit manual-unsuspension restore case above taking precedence for
  that entry.

## Affected parts of the app

- The Anki add-on's sync core and background sync flow.
- Inspection of Anki card suspension state and the existing archive tracking.
- The add-on's HTTP client to the app server.
- Sync progress and result reporting for any new archive/restore work.
- Unit tests against the fake collection and the local real-Anki regression
  check.
- The app server's Anki sync API and its existing global/set archive and
  restore operations.

## Constraints

- Anki 2.1.50+ compatibility; public Anki APIs only.
- The add-on runs inside Anki's bundled Python with stdlib and bundled PyQt;
  no new package dependencies without approval.
- Use the existing bearer-token configuration and HTTPS only. Never log or
  expose the token.
- No AnkiConnect and no helper app.
- Preserve note-shape parity, guid deduplication, deck placement, audio
  handling, migration behavior, and counter-based progress.
- Nothing is deleted from Anki by this change; the existing approved global
  tombstone exception is unchanged.
- Preserve compatibility with older servers when the new operation is
  unavailable, without breaking the existing sync flow.
- A manual suspension archives when any card is suspended; a manual restore
  requires all of the note's cards to be unsuspended.

## Out of scope

- Syncing Anki field edits, translations, sentences, or other note content
  back to the app.
- Permanent deletion of app entries or Anki notes from this flow.
- New Anki dialog settings, config keys, or app UI changes.
- Changing the existing app-to-Anki archive/restore flow except for the
  explicitly agreed manual-unsuspension restore case.
- A release or `human_version` bump.

## Open questions

- How can the add-on reliably distinguish a manual card-state change from
  suspension performed by the add-on itself across sync runs, including
  partial multi-card states and the existing archive tracking tag?
- How will each tagged note be mapped to its global or personal-set entry so
  the correct app operation is called?
- How should Anki-to-app propagation be ordered with the existing app-to-Anki
  archive phase so a manual unsuspension can restore an archived entry without
  being immediately re-suspended?
- What request/response and partial-failure behavior should the server use for
  archive and restore operations initiated by the add-on?

## Source

- Conversation with Michal Pawlicki, 2026-12-31.
