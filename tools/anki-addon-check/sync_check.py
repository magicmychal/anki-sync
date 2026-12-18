#!/usr/bin/env python3
"""Local real-Anki check for the sync add-on (sync.py at the repository root).

Runs the add-on's sync_collection against a THROWAWAY collection created with
Anki's own backend (the official `anki` wheel — the same Rust code the Anki
GUI uses) and asserts the anki-sync-deck-progress + anki-card-front-context
behaviour:

  1. With the "LL Language Stories" notetype PRE-EXISTING and its templates
     pinned to Default (as Anki's GUI creates it, or an .apkg import whose
     deck id is absent) — the regression case — every card of every lls_-tagged
     note still lands in the payload deck `Language Skill Up::German::<date>`
     (col.set_deck does the move), not in Default.
  2. A re-sync moves cards that a previous (buggy) sync left in Default into
     the new payload deck.
  3. .apkg-imported notes (same guid, no lls_ tag) are never moved.
  4. on_progress fires once per entry with (done, total).
  5. A notetype created by an OLD release (pre-2026-11-07 templates) is upgraded
     in place on sync: templates match CARD_TEMPLATES (sentence on each front,
     {{Audio}} only in the backs), all five fields present.

Local-only by decision (same ADRs as the app repository's tools/anki-import-check):
NOT part of CI,
NOT in the Docker image. Setup and usage: see README.md in this directory.

Usage:
    python sync_check.py [--addon-dir PATH]

--addon-dir defaults to the repository root (../.. relative to this file).
"""

import argparse
import base64
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))


def fail(msg: str) -> None:
    print(f"FAIL: {msg}", file=sys.stderr)
    sys.exit(1)


def make_payload(deck, entries):
    return {"lang": "en", "speed": 1.0, "deck": deck, "total": len(entries), "entries": entries}


def sample_entries():
    return [
        {"id": "w1", "german": "der Arzt", "translation": "doctor",
         "sentenceDe": "Ich gehe zum Arzt.", "sentenceTrans": "I go to the doctor.",
         "audioBase64": base64.b64encode(b"\x01\x02\x03\x04").decode()},
        {"id": "w2", "german": "das Krankenhaus", "translation": "hospital",
         "sentenceDe": "", "sentenceTrans": "", "audioBase64": None},
    ]


def pin_model_to_default(col, sync):
    """Pre-create the notetype with templates pinned to Default — the case the
    fake collection cannot reproduce faithfully and that made synced cards land
    in Default (template did wins over the deck id passed to add_note)."""
    model = col.models.new(sync.MODEL_NAME)
    for name in sync.FIELD_NAMES:
        col.models.add_field(model, col.models.new_field(name))
    for tmpl in sync.CARD_TEMPLATES:
        t = col.models.new_template(tmpl["Name"])
        t["qfmt"] = tmpl["Front"]
        t["afmt"] = tmpl["Back"]
        t["did"] = 1  # Default
        col.models.add_template(model, t)
    model["did"] = 1
    col.models.add_dict(model)


def card_deck_names(col, note):
    return [col.decks.name(c.did) for c in note.cards()]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--addon-dir", default=os.path.join(HERE, "..", ".."))
    args = parser.parse_args()
    sys.path.insert(0, os.path.abspath(args.addon_dir))

    try:
        from anki.collection import Collection
    except ImportError:
        fail("the official `anki` wheel is required — see README.md in this directory")
    import sync

    tmp = tempfile.mkdtemp(prefix="anki-addon-check-")
    col = Collection(os.path.join(tmp, "collection.anki2"))
    deck = "Language Skill Up::German::2026-11-10"
    payload = make_payload(deck, sample_entries())

    # --- case 1: pre-existing notetype pinned to Default ---
    pin_model_to_default(col, sync)
    progress = []
    result = sync.sync_collection(col, payload, on_progress=lambda d, t: progress.append((d, t)))
    # w2 has no sentence at all, so it is not a "skipped audio" case (that
    # count is only for entries whose server-side synthesis failed).
    if result["added"] != 2 or result["skipped_audio"] != 0:
        fail(f"unexpected counts: {result}")
    if progress != [(1, 2), (2, 2)]:
        fail(f"on_progress calls wrong: {progress}")
    deck_id = col.decks.id(deck)
    for nid in col.find_notes("tag:lls_*"):
        note = col.get_note(nid)
        names = card_deck_names(col, note)
        if any(n != deck for n in names):
            fail(f"note {nid} cards in wrong decks {names} — expected [{deck!r}]")
    if not os.path.exists(os.path.join(col.media.dir(), "lls_w1.mp3")):
        fail("media file lls_w1.mp3 missing from the collection media dir")
    print("case 1 ok: cards land in the dated deck even with the model pinned to Default")

    # --- case 2: re-sync moves cards left in Default into the new deck ---
    for nid in col.find_notes("tag:lls_*"):
        for card in col.get_note(nid).cards():
            card.did = 1
            col.update_card(card)
    deck2 = "Language Skill Up::German::2026-11-11"
    result2 = sync.sync_collection(col, make_payload(deck2, sample_entries()))
    if result2["updated"] != 2:
        fail(f"re-sync counts wrong: {result2}")
    for nid in col.find_notes("tag:lls_*"):
        names = card_deck_names(col, col.get_note(nid))
        if any(n != deck2 for n in names):
            fail(f"after re-sync note {nid} cards in wrong decks {names} — expected [{deck2!r}]")
    print("case 2 ok: re-sync moves misplaced cards into the new dated deck")

    # --- case 3: .apkg-imported note (same guid, no lls_ tag) is never moved ---
    tmp3 = tempfile.mkdtemp(prefix="anki-addon-check-")
    col3 = Collection(os.path.join(tmp3, "collection.anki2"))
    pin_model_to_default(col3, sync)
    imported = col3.new_note(col3.models.by_name(sync.MODEL_NAME))
    imported.guid = sync.note_guid("der Arzt")  # same guid as w1, no lls_ tag
    imported["German"] = "der Arzt"
    col3.add_note(imported, 1)  # .apkg import lands in its own deck
    result3 = sync.sync_collection(col3, payload)
    if result3["already_present"] != 1 or result3["added"] != 1 or result3["updated"] != 0:
        fail(f"dedup counts wrong: {result3}")
    names = card_deck_names(col3, col3.get_note(imported.id))
    if any(n != "Default" for n in names):
        fail(f"untagged .apkg-style note was moved: {names}")
    print("case 3 ok: untagged (guid-matched) notes are never moved")

    # --- case 4: fresh model created by the sync is pinned to the deck ---
    tmp2 = tempfile.mkdtemp(prefix="anki-addon-check-")
    col2 = Collection(os.path.join(tmp2, "collection.anki2"))
    sync.sync_collection(col2, payload)
    model = col2.models.by_name(sync.MODEL_NAME)
    if model["did"] != col2.decks.id(deck):
        fail(f"fresh model did {model['did']} != deck id {col2.decks.id(deck)}")
    for t in model["tmpls"]:
        if t.get("did") != col2.decks.id(deck):
            fail(f"fresh template {t['name']!r} did {t.get('did')} not pinned to the deck")
    print("case 4 ok: model created by the sync is pinned to the payload deck")

    # --- case 5: an old notetype (pre-2026-11-07 templates) is upgraded in place ---
    tmp5 = tempfile.mkdtemp(prefix="anki-addon-check-")
    col5 = Collection(os.path.join(tmp5, "collection.anki2"))
    old = col5.models.new(sync.MODEL_NAME)
    for name in sync.FIELD_NAMES:
        col5.models.add_field(old, col5.models.new_field(name))
    for tmpl in (
        {"Name": "Translation → DE", "Front": "{{Translation}}",
         "Back": '{{FrontSide}}<hr id="answer">{{German}}{{Audio}}{{SentenceDe}}'},
        {"Name": "DE → Translation", "Front": "{{German}}{{Audio}}",
         "Back": '{{FrontSide}}<hr id="answer">{{Translation}}{{SentenceDe}}{{SentenceTrans}}'},
    ):
        t = col5.models.new_template(tmpl["Name"])
        t["qfmt"] = tmpl["Front"]
        t["afmt"] = tmpl["Back"]
        col5.models.add_template(old, t)
    col5.models.add_dict(old)
    sync.sync_collection(col5, payload)
    upgraded = col5.models.by_name(sync.MODEL_NAME)
    for want, got in zip(sync.CARD_TEMPLATES, upgraded["tmpls"]):
        if got["qfmt"] != want["Front"] or got["afmt"] != want["Back"]:
            fail(f"notetype not upgraded: template {got['name']!r} is qfmt={got['qfmt']!r} afmt={got['afmt']!r}, "
                 f"expected qfmt={want['Front']!r} afmt={want['Back']!r}")
    for t in upgraded["tmpls"]:
        if "{{Audio}}" in t["qfmt"]:
            fail(f"template {t['name']!r} still has audio on the question side")
        if "{{Audio}}" not in t["afmt"]:
            fail(f"template {t['name']!r} lacks audio on the answer side")
    if [f["name"] for f in upgraded["flds"]] != sync.FIELD_NAMES:
        fail(f"fields after upgrade: {[f['name'] for f in upgraded['flds']]}")
    print("case 5 ok: old notetype templates are upgraded to the current layout on sync")

    print("ALL OK")


if __name__ == "__main__":
    main()
