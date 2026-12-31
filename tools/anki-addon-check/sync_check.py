#!/usr/bin/env python3
"""Local real-Anki check for the sync add-on (sync.py at the repository root).

Runs the add-on's sync_collection against a THROWAWAY collection created with
Anki's own backend (the official `anki` wheel — the same Rust code the Anki
GUI uses) and asserts the anki-sync-deck-progress + anki-card-front-context
behaviour:

  1. With the "genau.academy" notetype PRE-EXISTING and its templates
     pinned to Default (as Anki's GUI creates it, or an .apkg import whose
     deck id is absent) — the regression case — every card of every ga_-tagged
     note still lands in the payload deck `genau.academy::German::<date>`
     (col.set_deck does the move), not in Default.
  2. A re-sync moves cards that a previous (buggy) sync left in Default into
     the new payload deck.
  3. .apkg-imported notes (same guid, no ga_ tag) are never moved.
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


def add_note_to_deck(col, sync, deck_name, entry_id, word):
    """Create a real note/cards in a specific deck for migration checks."""
    if col.models.by_name(sync.MODEL_NAME) is None:
        pin_model_to_default(col, sync)
    deck_id = col.decks.id(deck_name)
    note = col.new_note(col.models.by_name(sync.MODEL_NAME))
    note.guid = sync.note_guid(word)
    note.tags = ["ga_%s" % entry_id]
    note["Word"] = word
    note["Translation"] = "translation"
    note["SentenceTarget"] = ""
    note["SentenceTrans"] = ""
    note["Audio"] = ""
    col.add_note(note, deck_id)
    # The helper model is pinned to Default; explicitly place every card in
    # the deck under test rather than relying on add_note's template did.
    col.set_deck(card_ids=[c.id for c in note.cards()], deck_id=deck_id)
    return note


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--addon-dir", default=os.path.join(HERE, "..", ".."))
    args = parser.parse_args()
    sys.path.insert(0, os.path.abspath(args.addon_dir))

    try:
        from anki.collection import Collection
        from anki.consts import QUEUE_TYPE_SUSPENDED
    except ImportError:
        fail("the official `anki` wheel is required — see README.md in this directory")
    import sync

    tmp = tempfile.mkdtemp(prefix="anki-addon-check-")
    col = Collection(os.path.join(tmp, "collection.anki2"))
    deck = "genau.academy::German::2026-11-10"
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
    for nid in col.find_notes("tag:ga_*"):
        note = col.get_note(nid)
        names = card_deck_names(col, note)
        if any(n != deck for n in names):
            fail(f"note {nid} cards in wrong decks {names} — expected [{deck!r}]")
    if not os.path.exists(os.path.join(col.media.dir(), "ga_w1.mp3")):
        fail("media file ga_w1.mp3 missing from the collection media dir")
    print("case 1 ok: cards land in the dated deck even with the model pinned to Default")

    # --- case 2: re-sync moves cards left in Default into the new deck ---
    for nid in col.find_notes("tag:ga_*"):
        for card in col.get_note(nid).cards():
            card.did = 1
            col.update_card(card)
    deck2 = "genau.academy::German::2026-11-11"
    result2 = sync.sync_collection(col, make_payload(deck2, sample_entries()))
    if result2["updated"] != 2:
        fail(f"re-sync counts wrong: {result2}")
    for nid in col.find_notes("tag:ga_*"):
        names = card_deck_names(col, col.get_note(nid))
        if any(n != deck2 for n in names):
            fail(f"after re-sync note {nid} cards in wrong decks {names} — expected [{deck2!r}]")
    print("case 2 ok: re-sync moves misplaced cards into the new dated deck")

    # --- case 3: .apkg-imported note (same guid, no ga_ tag) is never moved ---
    tmp3 = tempfile.mkdtemp(prefix="anki-addon-check-")
    col3 = Collection(os.path.join(tmp3, "collection.anki2"))
    pin_model_to_default(col3, sync)
    imported = col3.new_note(col3.models.by_name(sync.MODEL_NAME))
    imported.guid = sync.note_guid("der Arzt")  # same guid as w1, no ga_ tag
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
    deck6 = "genau.academy::German::2026-12-27"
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
    audio_timeline = []

    class FakeRes(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def two_phase_opener(req, timeout=None):
        url = req.full_url
        if "/api/anki-sync/sets" in url:
            return FakeRes(json.dumps({"sets": []}).encode())
        if "/api/anki-sync/archived" in url:
            raise urllib.error.HTTPError(url, 404, "Not Found", {}, io.BytesIO(b"{}"))
        if "/api/anki-sync/glossary" in url:
            if "audio=0" not in url:
                fail("the notes phase must ask for text only (?audio=0 in %r)" % url)
            return FakeRes(json.dumps(make_payload(deck6, entries6)).encode())
        if "/api/anki-sync/audio" in url:
            notes_at_audio.append(len(col6.find_notes("tag:ga_*")))
            body = json.loads(req.data.decode())
            audio_timeline.append(("request", None))
            audio_calls.append(body)
            if audio_failures[0]:
                audio_failures[0] -= 1
                raise urllib.error.HTTPError(url, 500, "boom", {}, io.BytesIO(b"{}"))
            return FakeRes(json.dumps({"entries": [
                {"id": eid, "audioBase64": base64.b64encode(b"\x05\x06").decode()}
                for eid in body["ids"]
            ]}).encode())
        fail("unexpected url %r" % url)

    def record_audio_progress(done, total, label):
        if label == sync.PHASE_AUDIO:
            audio_timeline.append(("progress", done, total))

    audio_timeline.clear()
    sync.sync_all(
        col6, "https://app.example.com", "t", opener=two_phase_opener,
        on_progress=record_audio_progress,
    )
    if notes_at_audio != [2]:
        fail("audio was requested before every note existed: %r" % (notes_at_audio,))
    if len(audio_calls) != 1 or sorted(audio_calls[0]["ids"]) != ["n1", "n2"]:
        fail("audio batches wrong: %r" % (audio_calls,))
    request_indexes = [i for i, event in enumerate(audio_timeline) if event[0] == "request"]
    progress_indexes = [i for i, event in enumerate(audio_timeline) if event[0] == "progress"]
    if not request_indexes or not progress_indexes or progress_indexes[0] > request_indexes[0]:
        fail("audio progress did not precede the first request: %r" % (audio_timeline,))
    audio_progress = [event[1:] for event in audio_timeline if event[0] == "progress"]
    if not audio_progress or audio_progress[-1] != (2, 2):
        fail("final audio progress was not (2, 2): %r" % (audio_progress,))
    if len(col6.find_notes("tag:ga_*")) != 2:
        fail("expected two notes after the sync")
    for eid in ("n1", "n2"):
        path = os.path.join(col6.media.dir(), "ga_%s.mp3" % eid)
        if not os.path.exists(path):
            fail("media file ga_%s.mp3 missing from the collection media dir" % eid)
    note6 = col6.get_note(col6.find_notes("tag:ga_n1")[0])
    if note6["Audio"] != "[sound:ga_n1.mp3]":
        fail("audio field not set: %r" % note6["Audio"])

    # an unchanged re-sync asks for no audio at all
    audio_calls.clear()
    notes_at_audio.clear()
    audio_timeline.clear()
    sync.sync_all(
        col6, "https://app.example.com", "t", opener=two_phase_opener,
        on_progress=record_audio_progress,
    )
    if audio_timeline:
        fail("an unchanged re-sync emitted audio progress: %r" % (audio_timeline,))
    if audio_calls:
        fail("an unchanged re-sync requested audio: %r" % (audio_calls,))
    if len(col6.find_notes("tag:ga_*")) != 2:
        fail("the re-sync duplicated notes")
    print("case 6 ok: notes land before any audio, and a re-sync requests none")

    # --- case 7: an interrupted audio phase keeps the notes; the next run resumes ---
    tmp7 = tempfile.mkdtemp(prefix="anki-addon-check-")
    col7 = Collection(os.path.join(tmp7, "collection.anki2"))
    audio_failures[0] = 2  # the audio POST and its one retry both fail
    audio_calls.clear()
    notes_at_audio.clear()
    audio_timeline.clear()
    result7 = sync.sync_all(col7, "https://app.example.com", "t", opener=two_phase_opener)
    if len(col7.find_notes("tag:ga_*")) != 2:
        fail("an interrupted audio phase lost notes: %d found" % len(col7.find_notes("tag:ga_*")))
    if not result7["failures"]:
        fail("an interrupted audio phase should report a failure")
    if os.path.exists(os.path.join(col7.media.dir(), "ga_n1.mp3")):
        fail("no media should have been written by the failed audio phase")
    audio_calls.clear()
    sync.sync_all(col7, "https://app.example.com", "t", opener=two_phase_opener)
    if len(audio_calls) != 1 or sorted(audio_calls[0]["ids"]) != ["n1", "n2"]:
        fail("the resume should fetch exactly the missing audio: %r" % (audio_calls,))
    if len(col7.find_notes("tag:ga_*")) != 2:
        fail("the resume duplicated notes")
    if not os.path.exists(os.path.join(col7.media.dir(), "ga_n1.mp3")):
        fail("the resume did not write the missing media")
    print("case 7 ok: an interrupted audio phase leaves the notes and the next run resumes")

    # --- case 8: legacy deck rename preserves its cards and note ---
    tmp8 = tempfile.mkdtemp(prefix="anki-addon-check-")
    col8 = Collection(os.path.join(tmp8, "collection.anki2"))
    old8 = "Language Skill Up::German::Legacy"
    new8 = "genau.academy::German::Legacy"
    note8 = add_note_to_deck(col8, sync, old8, "legacy_rename", "der Legacy")
    if not sync.has_legacy_data(col8):
        fail("legacy deck was not detected before migration")
    sync.migrate_decks(col8)
    if col8.decks.by_name(old8) is not None or col8.decks.by_name(new8) is None:
        fail("legacy deck was not renamed to %r" % new8)
    if col8.get_note(note8.id) is None:
        fail("rename lost the legacy note")
    names8 = card_deck_names(col8, col8.get_note(note8.id))
    if any(name != new8 for name in names8):
        fail("rename changed card placement: %r" % names8)
    print("case 8 ok: legacy deck rename preserves note and cards")

    # --- case 9: an existing target deck merges without losing either note ---
    tmp9 = tempfile.mkdtemp(prefix="anki-addon-check-")
    col9 = Collection(os.path.join(tmp9, "collection.anki2"))
    old9 = "Language Skill Up::German::Legacy"
    new9 = "genau.academy::German::Legacy"
    old_note9 = add_note_to_deck(col9, sync, old9, "legacy_old", "der Alte")
    target_note9 = add_note_to_deck(col9, sync, new9, "legacy_target", "der Ziel")
    card_ids_before = {c.id for note in (old_note9, target_note9) for c in note.cards()}
    sync.migrate_decks(col9)
    if col9.decks.by_name(old9) is not None or col9.decks.by_name(new9) is None:
        fail("target collision did not merge the legacy deck")
    if col9.decks.by_name("Language Skill Up::German") is not None:
        fail("empty legacy parent deck remains after merge")
    if col9.get_note(old_note9.id) is None or col9.get_note(target_note9.id) is None:
        fail("merge lost a note")
    # Collection has no public notes iterable; use the two known notes and
    # verify their card ids and destinations instead.
    old_note9 = col9.get_note(old_note9.id)
    target_note9 = col9.get_note(target_note9.id)
    card_ids_after = {c.id for note in (old_note9, target_note9) for c in note.cards()}
    if card_ids_after != card_ids_before:
        fail("merge duplicated or lost cards")
    if any(name != new9 for name in card_deck_names(col9, old_note9)):
        fail("merged cards did not move to the target deck")
    print("case 9 ok: existing target deck merges cards without losing notes")

    # --- case 10: approved destructive fallback after an injected merge failure ---
    tmp10 = tempfile.mkdtemp(prefix="anki-addon-check-")
    col10 = Collection(os.path.join(tmp10, "collection.anki2"))
    old10 = "Language Skill Up::German::Legacy"
    new10 = "genau.academy::German::Legacy"
    unrelated10 = "Other::Deck"
    add_note_to_deck(col10, sync, old10, "legacy_fallback", "der Fallback")
    target_note10 = add_note_to_deck(col10, sync, new10, "legacy_target_fallback", "der ZielFallback")
    unrelated_note10 = add_note_to_deck(col10, sync, unrelated10, "unrelated_fallback", "der Unrelated")
    original_merge = sync._merge_deck_into_target

    def fail_merge(*args, **kwargs):
        raise RuntimeError("injected merge failure")

    sync._merge_deck_into_target = fail_merge
    try:
        sync.migrate_decks(col10)
    finally:
        sync._merge_deck_into_target = original_merge
    if col10.decks.by_name(old10) is not None or col10.decks.by_name("Language Skill Up::German") is not None:
        fail("fallback left the old deck or its parent behind")
    if col10.decks.by_name(new10) is None or col10.decks.by_name(unrelated10) is None:
        fail("fallback removed the target or unrelated deck")
    if col10.get_note(target_note10.id) is None or col10.get_note(unrelated_note10.id) is None:
        fail("fallback removed target or unrelated notes")
    print("case 10 ok: fallback removes only the failed legacy deck tree")

    # --- case 11: legacy media is copied using the 2.1.50 public surface ---
    tmp11 = tempfile.mkdtemp(prefix="anki-addon-check-")
    col11 = Collection(os.path.join(tmp11, "collection.anki2"))
    legacy11 = "lls_legacy.mp3"
    destination11 = "ga_legacy.mp3"
    media_dir11 = col11.media.dir()
    with open(os.path.join(media_dir11, legacy11), "wb") as f:
        f.write(b"legacy audio")
    media_note11 = add_note_to_deck(col11, sync, "genau.academy::German::Media", "legacy_media_note", "der Media")
    media_note11.tags = ["lls_legacy_media_note"]
    media_note11["Audio"] = "[sound:lls_legacy.mp3]"
    col11.update_note(media_note11)
    sync.migrate_notes_and_media(col11)
    if not os.path.exists(os.path.join(media_dir11, legacy11)):
        fail("media migration deleted the old file")
    if not os.path.exists(os.path.join(media_dir11, destination11)):
        fail("media migration did not create the ga_ copy")
    with open(os.path.join(media_dir11, destination11), "rb") as f:
        if f.read() != b"legacy audio":
            fail("media migration changed the audio bytes")
    migrated_note11 = col11.get_note(media_note11.id)
    if migrated_note11["Audio"] != "[sound:ga_legacy.mp3]":
        fail("legacy Audio field was not updated: %r" % migrated_note11["Audio"])
    if "ga_legacy_media_note" not in migrated_note11.tags or "lls_legacy_media_note" in migrated_note11.tags:
        fail("legacy note tag was not migrated: %r" % migrated_note11.tags)
    print("case 11 ok: legacy media and note are migrated without deleting the old file")

    # --- case 12: archive retrieval and completion progress with real notes ---
    tmp_archive = tempfile.mkdtemp(prefix="anki-addon-check-archive-")
    col_archive = Collection(os.path.join(tmp_archive, "collection.anki2"))
    archive_deck = "genau.academy::German::Archive"
    add_note_to_deck(col_archive, sync, archive_deck, "archive_word", "der Archiv")
    add_note_to_deck(col_archive, sync, archive_deck, "delete_me", "der Löschen")
    archived_payload = {
        "sets": [],
        "words": [{"id": "archive_word"}],
        "tombstones": [{"entryId": "delete_me", "scope": "global"}],
        "total": 1,
    }

    def archive_opener(req, timeout=None):
        url = req.full_url
        if "/api/anki-sync/sets" in url:
            return FakeRes(json.dumps({"sets": []}).encode())
        if "/api/anki-sync/glossary" in url:
            return FakeRes(json.dumps(make_payload(archive_deck, [])).encode())
        if "/api/anki-sync/archived" in url:
            return FakeRes(json.dumps(archived_payload).encode())
        fail("unexpected archive-case url %r" % url)

    archive_progress = []
    archive_result = sync.sync_all(
        col_archive, "https://app.example.com", "t", opener=archive_opener,
        on_progress=lambda done, total, label: archive_progress.append((done, total))
        if label == sync.PHASE_ARCHIVE else None,
    )
    if archive_progress != [(1, 2), (2, 2)]:
        fail("archive progress wrong: %r" % (archive_progress,))
    archived_ids = col_archive.find_notes("tag:ga_archive_word")
    if len(archived_ids) != 1:
        fail("expected one archived note, found %r" % (archived_ids,))
    archived_note = col_archive.get_note(archived_ids[0])
    archived_cards = archived_note.cards()
    if not archived_cards or any(card.queue != QUEUE_TYPE_SUSPENDED for card in archived_cards):
        fail("archived note cards were not suspended: %r" % (archived_cards,))
    if col_archive.find_notes("tag:ga_delete_me"):
        fail("global tombstone did not delete its note")
    if archive_result["archive"]["suspended"] != 1 or archive_result["archive"]["deleted"] != 1:
        fail("archive result counts changed: %r" % (archive_result["archive"],))
    print("case 12 ok: archive progress suspends and deletes the expected real notes")

    # --- case 13: fresh legacy collection reports all four migration phases ---
    tmp_migration_progress = tempfile.mkdtemp(prefix="anki-addon-check-migration-progress-")
    col_migration = Collection(os.path.join(tmp_migration_progress, "collection.anki2"))
    old_migration = "Language Skill Up::German::Legacy"
    new_migration = "genau.academy::German::Legacy"
    migration_note = add_note_to_deck(
        col_migration, sync, old_migration, "legacy_progress", "der Progress",
    )
    legacy_media = "lls_progress.mp3"
    destination_media = "ga_progress.mp3"
    migration_media_dir = col_migration.media.dir()
    with open(os.path.join(migration_media_dir, legacy_media), "wb") as f:
        f.write(b"legacy progress audio")
    migration_note.tags = ["lls_legacy_progress"]
    migration_note["Audio"] = "[sound:lls_progress.mp3]"
    col_migration.update_note(migration_note)
    migration_progress = []
    sync.migrate_collection(
        col_migration,
        on_progress=lambda done, total: migration_progress.append((done, total)),
    )
    if migration_progress != [(1, 4), (2, 4), (3, 4), (4, 4)]:
        fail("migration progress wrong: %r" % (migration_progress,))
    if col_migration.decks.by_name(old_migration) is not None or col_migration.decks.by_name(new_migration) is None:
        fail("migration progress case did not preserve the deck rename")
    migrated_note = col_migration.get_note(migration_note.id)
    if "ga_legacy_progress" not in migrated_note.tags or "lls_legacy_progress" in migrated_note.tags:
        fail("migration progress case did not migrate the note tag")
    if migrated_note["Audio"] != "[sound:ga_progress.mp3]":
        fail("migration progress case did not migrate the Audio reference")
    if not os.path.exists(os.path.join(migration_media_dir, legacy_media)):
        fail("migration progress case deleted the old media")
    if not os.path.exists(os.path.join(migration_media_dir, destination_media)):
        fail("migration progress case did not copy the media")
    if any(name != new_migration for name in card_deck_names(col_migration, migrated_note)):
        fail("migration progress case changed card placement")
    print("case 13 ok: migration reports four phases and preserves rename/media behavior")

    print("ALL OK")


if __name__ == "__main__":
    main()
