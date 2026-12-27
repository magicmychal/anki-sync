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
  6. notes-first-audio: sync_all writes every note first (the pulls ask for
     ?audio=0) and only then requests audio, one POST per deck; an unchanged
     re-sync requests no audio at all; a sync interrupted in the audio phase
     keeps all its notes and the next run fetches only what is missing.

Local-only by decision (same ADRs as the app repository's tools/anki-import-check):
NOT part of CI,
NOT in the Docker image. Setup and usage: see README.md in this directory.

Usage:
    python sync_check.py [--addon-dir PATH]

--addon-dir defaults to the repository root (../.. relative to this file).
"""

import argparse
import base64
import io
import json
import os
import sys
import tempfile
import urllib.error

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
    # target-language-beta renamed the field: use the current names, not "German".
    imported["Word"] = "der Arzt"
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
    # Pre-rename field names (target-language-beta renamed them in place): the
    # legacy templates below reference {{German}}/{{SentenceDe}}, so the old
    # notetype must actually carry those fields or Anki refuses to add it.
    for name in ("German", "Translation", "SentenceDe", "SentenceTrans", "Audio"):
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

    # --- case 6: notes-first-audio — notes first, then audio ---
    tmp6 = tempfile.mkdtemp(prefix="anki-addon-check-")
    col6 = Collection(os.path.join(tmp6, "collection.anki2"))
    deck6 = "Language Skill Up::German::2026-12-27"
    entries6 = [
        {"id": "n1", "word": "der Arzt", "translation": "doctor",
         "sentenceTarget": "Ich gehe zum Arzt.", "sentenceTrans": "I go to the doctor.",
         "audioBase64": None},
        {"id": "n2", "word": "das Brot", "translation": "bread",
         "sentenceTarget": "Das Brot ist frisch.", "sentenceTrans": "The bread is fresh.",
         "audioBase64": None},
    ]
    audio_calls = []
    notes_at_audio = []
    audio_failures = [0]

    class FakeRes(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def two_phase_opener(req, timeout=None):
        url = req.full_url
        if "/api/anki-sync/sets" in url:
            return FakeRes(json.dumps({"sets": []}).encode())
        if "/api/anki-sync/glossary" in url:
            if "audio=0" not in url:
                fail("the notes phase must ask for text only (?audio=0 in %r)" % url)
            return FakeRes(json.dumps(make_payload(deck6, entries6)).encode())
        if "/api/anki-sync/audio" in url:
            notes_at_audio.append(len(col6.find_notes("tag:lls_*")))
            body = json.loads(req.data.decode())
            audio_calls.append(body)
            if audio_failures[0]:
                audio_failures[0] -= 1
                raise urllib.error.HTTPError(url, 500, "boom", {}, io.BytesIO(b"{}"))
            return FakeRes(json.dumps({"entries": [
                {"id": eid, "audioBase64": base64.b64encode(b"\x05\x06").decode()}
                for eid in body["ids"]
            ]}).encode())
        fail("unexpected url %r" % url)

    sync.sync_all(col6, "https://app.example.com", "t", opener=two_phase_opener)
    if notes_at_audio != [2]:
        fail("audio was requested before every note existed: %r" % (notes_at_audio,))
    if len(audio_calls) != 1 or sorted(audio_calls[0]["ids"]) != ["n1", "n2"]:
        fail("audio batches wrong: %r" % (audio_calls,))
    if len(col6.find_notes("tag:lls_*")) != 2:
        fail("expected two notes after the sync")
    for eid in ("n1", "n2"):
        path = os.path.join(col6.media.dir(), "lls_%s.mp3" % eid)
        if not os.path.exists(path):
            fail("media file lls_%s.mp3 missing from the collection media dir" % eid)
    note6 = col6.get_note(col6.find_notes("tag:lls_n1")[0])
    if note6["Audio"] != "[sound:lls_n1.mp3]":
        fail("audio field not set: %r" % note6["Audio"])

    # an unchanged re-sync asks for no audio at all
    audio_calls.clear()
    notes_at_audio.clear()
    sync.sync_all(col6, "https://app.example.com", "t", opener=two_phase_opener)
    if audio_calls:
        fail("an unchanged re-sync requested audio: %r" % (audio_calls,))
    if len(col6.find_notes("tag:lls_*")) != 2:
        fail("the re-sync duplicated notes")
    print("case 6 ok: notes land before any audio, and a re-sync requests none")

    # --- case 7: an interrupted audio phase keeps the notes; the next run resumes ---
    tmp7 = tempfile.mkdtemp(prefix="anki-addon-check-")
    col7 = Collection(os.path.join(tmp7, "collection.anki2"))
    audio_failures[0] = 2  # the audio POST and its one retry both fail
    audio_calls.clear()
    notes_at_audio.clear()
    result7 = sync.sync_all(col7, "https://app.example.com", "t", opener=two_phase_opener)
    if len(col7.find_notes("tag:lls_*")) != 2:
        fail("an interrupted audio phase lost notes: %d found" % len(col7.find_notes("tag:lls_*")))
    if not result7["failures"]:
        fail("an interrupted audio phase should report a failure")
    if os.path.exists(os.path.join(col7.media.dir(), "lls_n1.mp3")):
        fail("no media should have been written by the failed audio phase")
    audio_calls.clear()
    sync.sync_all(col7, "https://app.example.com", "t", opener=two_phase_opener)
    if len(audio_calls) != 1 or sorted(audio_calls[0]["ids"]) != ["n1", "n2"]:
        fail("the resume should fetch exactly the missing audio: %r" % (audio_calls,))
    if len(col7.find_notes("tag:lls_*")) != 2:
        fail("the resume duplicated notes")
    if not os.path.exists(os.path.join(col7.media.dir(), "lls_n1.mp3")):
        fail("the resume did not write the missing media")
    print("case 7 ok: an interrupted audio phase leaves the notes and the next run resumes")

    print("ALL OK")


if __name__ == "__main__":
    main()
