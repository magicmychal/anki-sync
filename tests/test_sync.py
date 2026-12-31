"""Tests for the sync core against a fake collection (no Anki needed).

Run with `python3 -m pytest anki-addon/tests` (or `python3 -m unittest`).
The assertions port the old server-side push tests (test/ankiConnect.test.ts,
removed with the server-side sync): same note shape as the .apkg export —
deck from the payload, model "genau.academy", five fields, content-based
guids, ga_<id> tags, ga_<id>.mp3 media — plus add/update/already-present
accounting and the 401 token mapping.
"""

import base64
import hashlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
import urllib.error
from unittest import mock
import zipfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import sync  # noqa: E402

ADDON_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))

# Anki's packaged-add-on manifest schema (qt/aqt/addons.py AddonManager
# ._manifest_schema): required keys "package" (folder name) and "name"
# (displayed); everything else optional but type-checked. Distributing with
# AnkiWeb-download keys ("package_name", "min_anki_version") fails
# jsonschema validation → "Invalid add-on manifest" on install.
ANKI_MANIFEST_SCHEMA = {
    "type": "object",
    "properties": {
        "package": {"type": "string", "minLength": 1},
        "name": {"type": "string"},
        "mod": {"type": "number"},
        "conflicts": {"type": "array", "items": {"type": "string"}},
        "min_point_version": {"type": "number"},
        "max_point_version": {"type": "number"},
        "branch_index": {"type": "number"},
        "human_version": {"type": "string"},
        "homepage": {"type": "string"},
    },
    "required": ["package", "name"],
}


class ManifestTests(unittest.TestCase):
    def test_manifest_validates_against_ankis_schema(self):
        with open(os.path.join(ADDON_DIR, "manifest.json"), encoding="utf-8") as f:
            manifest = json.load(f)
        for key in ANKI_MANIFEST_SCHEMA["required"]:
            self.assertIn(key, manifest)
        props = ANKI_MANIFEST_SCHEMA["properties"]
        for key, value in manifest.items():
            self.assertIn(key, props, "unknown manifest key %r" % key)
            expected = props[key]["type"]
            actual = {str: "string", int: "number", float: "number", list: "array", dict: "object"}[type(value)]
            self.assertEqual(actual, expected, "manifest key %r has wrong type" % key)
            if "minLength" in props[key]:
                self.assertGreaterEqual(len(value), props[key]["minLength"])
        # package must be a valid add-on folder name
        self.assertRegex(manifest["package"], r"^\w+$")
        # min Anki 2.1.50+ → point version 50 (2.1.x); newer releases use int_version()
        self.assertGreaterEqual(manifest["min_point_version"], 50)

    def test_built_ankiaddon_has_manifest_and_init_at_zip_root(self):
        subprocess.run(["bash", os.path.join(ADDON_DIR, "build.sh")], check=True, capture_output=True)
        pkg = os.path.join(ADDON_DIR, "dist", "genau-academy-sync.ankiaddon")
        self.assertTrue(os.path.exists(pkg))
        with zipfile.ZipFile(pkg) as z:
            names = set(z.namelist())
            # Anki reads manifest.json from the zip ROOT (zfile.open("manifest.json"))
            self.assertIn("manifest.json", names)
            self.assertIn("__init__.py", names)
            self.assertIn("sync.py", names)
            self.assertIn("dialog.py", names)  # anki-audio-speed: the options dialog ships too
            manifest = json.loads(z.read("manifest.json").decode())
        self.assertEqual(manifest["package"], "genau_academy_sync")



def make_entries():
    return [
        {
            "id": "w1",
            "word": "der Arzt",
            "translation": "doctor",
            "sentenceTarget": "Ich gehe zum Arzt.",
            "sentenceTrans": "I go to the doctor.",
            "audioBase64": base64.b64encode(b"\x01\x02\x03\x04").decode(),
        },
        {
            "id": "w2",
            "word": "das Krankenhaus",
            "translation": "hospital",
            "sentenceTarget": "",
            "sentenceTrans": "",
            "audioBase64": None,
        },
    ]


def make_payload(entries=None):
    return {
        "lang": "en",
        "speed": 1.0,
        "deck": "genau.academy::German::2026-11-09",
        "entries": make_entries() if entries is None else entries,
    }


# --- a minimal fake of the mw.col API surface the sync uses ---


class FakeCard:
    def __init__(self, card_id, did, ord=0):
        self.id = card_id
        self.did = did
        self.ord = ord
        self.suspended = False

    def current_deck_id(self):
        return self.did


class FakeNote:
    def __init__(self, model):
        self.model = model
        self.fields = [""] * len(model["flds"])
        self.tags = []
        self.guid = ""
        self.id = None
        self._cards = []

    def __setitem__(self, field_name, value):
        self.fields[self.model["flds"].index(next(f for f in self.model["flds"] if f["name"] == field_name))] = value

    def __getitem__(self, field_name):
        return self.fields[self.model["flds"].index(next(f for f in self.model["flds"] if f["name"] == field_name))]

    def keys(self):
        return [field["name"] for field in self.model["flds"]]

    def __contains__(self, field_name):
        return field_name in self.keys()

    def cards(self):
        return list(self._cards)


class FakeModels:
    def __init__(self):
        self.models = {}

    def by_name(self, name):
        return self.models.get(name)

    def new(self, name):
        return {"name": name, "flds": [], "tmpls": [], "css": ""}

    def new_field(self, name):
        return {"name": name}

    def add_field(self, model, field):
        model["flds"].append(field)

    def new_template(self, name):
        return {"name": name, "qfmt": "", "afmt": ""}

    def add_template(self, model, tmpl):
        model["tmpls"].append(tmpl)

    def add_dict(self, model):
        self.models[model["name"]] = model

    def _sync_name_keys(self):
        for key, model in list(self.models.items()):
            if key != model["name"]:
                del self.models[key]
                self.models[model["name"]] = model

    def update_dict(self, model):
        self.saved = getattr(self, "saved", 0) + 1
        self.models[model["name"]] = model
        self._sync_name_keys()

    def save(self, model=None, **kwargs):
        self.saved = getattr(self, "saved", 0) + 1
        self._sync_name_keys()


class FakeDeckNameId:
    """Non-iterable DeckNameId-shaped result used by compatibility tests."""

    def __init__(self, name, deck_id):
        self.name = name
        self.id = deck_id


class FakeDecks:
    def __init__(self):
        self.names = {}
        self.types = {}
        self.rename_calls = []
        self.remove_calls = []
        self.object_results = False
        self._col = None

    def id(self, name):
        if name not in self.names:
            self.names[name] = len(self.names) + 1
        return self.names[name]

    def id_for_name(self, name):
        return self.names.get(name)

    def by_name(self, name):
        deck_id = self.names.get(name)
        if deck_id is None:
            return None
        return {"id": deck_id, "name": name, "type": self.types.get(deck_id, 0)}

    def all_names_and_ids(self):
        if self.object_results:
            return [
                FakeDeckNameId(name, deck_id)
                for name, deck_id in self.names.items()
            ]
        return list(self.names.items())

    def _resolve_id(self, deck_or_id):
        if isinstance(deck_or_id, dict):
            return deck_or_id["id"]
        if isinstance(deck_or_id, int):
            return deck_or_id
        # The old implementation passed a name. Accepting it in the fake keeps
        # the pre-Task-3 tests runnable; the new tests assert that IDs are used.
        return self.names.get(deck_or_id)

    def rename(self, deck_or_id, new_name):
        self.rename_calls.append((deck_or_id, new_name))
        deck_id = self._resolve_id(deck_or_id)
        old_name = next((name for name, did in self.names.items() if did == deck_id), None)
        if old_name is None:
            raise KeyError(deck_or_id)
        snapshot = list(self.names.items())
        updates = {}
        for name, did in snapshot:
            if name == old_name or name.startswith(old_name + "::"):
                updated = new_name + name[len(old_name):]
                existing_id = self.names.get(updated)
                if existing_id is not None and existing_id != did:
                    raise ValueError("deck name collision: %s" % updated)
                updates[name] = (updated, did)
        for old in updates:
            del self.names[old]
        for updated, did in updates.values():
            self.names[updated] = did

    def remove(self, dids):
        self.remove_calls.append(list(dids))
        removed_ids = set()
        for deck_id in dids:
            old_name = next((name for name, did in self.names.items() if did == deck_id), None)
            if old_name is None:
                continue
            removed_ids.add(deck_id)
            for name, did in list(self.names.items()):
                if did == deck_id or name.startswith(old_name + "::"):
                    removed_ids.add(did)
        for name, deck_id in list(self.names.items()):
            if deck_id in removed_ids:
                del self.names[name]
                self.types.pop(deck_id, None)

        col = getattr(self, "_col", None)
        if col is not None:
            affected_notes = set()
            for note in col.notes:
                kept_cards = []
                for card in note._cards:
                    if card.did in removed_ids:
                        affected_notes.add(note.id)
                    else:
                        kept_cards.append(card)
                note._cards = kept_cards
            col.notes = [
                note for note in col.notes
                if not (note.id in affected_notes and not note._cards)
                and not (getattr(note, "deck_id", None) in removed_ids and not note._cards)
            ]


class FakeMedia:
    """Mirrors the modern backend with a real temporary media directory.

    The compatibility ``files`` dict remains available to existing tests;
    ``dir()`` synchronizes it with disk so the public Anki 2.1.50 media API
    can be exercised without relying on the fake-only ``files()`` method.
    """

    def __init__(self):
        self.files = {}
        self.trashed = []
        self._tempdir = tempfile.TemporaryDirectory()

    def _path(self, filename):
        return os.path.join(self._tempdir.name, filename)

    def dir(self):
        # Files assigned through the compatibility dict become real files;
        # files created directly in the directory become visible in ``files``.
        for filename, data in self.files.items():
            path = self._path(filename)
            if not os.path.exists(path):
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "wb") as f:
                    f.write(bytes(data))
        for filename in os.listdir(self._tempdir.name):
            path = self._path(filename)
            if os.path.isfile(path):
                with open(path, "rb") as f:
                    self.files[filename] = f.read()
        return self._tempdir.name

    def have(self, filename):
        return filename in self.files or os.path.exists(self._path(filename))

    def trash_files(self, fnames):
        for f in fnames:
            self.trashed.append(f)
            self.files.pop(f, None)
            path = self._path(f)
            if os.path.exists(path):
                os.remove(path)

    def write_data(self, filename, data):
        if filename in self.files or os.path.exists(self._path(filename)):
            # Backend renames instead of overwriting on a name conflict.
            root, dot, ext = filename.rpartition(".")
            filename = "%s_2%s%s" % (root, dot, ext)
        self.files[filename] = bytes(data)
        path = self._path(filename)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(bytes(data))


class FakeSched:
    """Mirrors the real col.sched scheduler API for suspend/unsuspend."""

    def __init__(self, col):
        self._col = col

    def suspend_cards(self, card_ids):
        ids = set(card_ids)
        for note in self._col.notes:
            for card in note._cards:
                if card.id in ids:
                    card.suspended = True

    def unsuspend_cards(self, card_ids):
        ids = set(card_ids)
        for note in self._col.notes:
            for card in note._cards:
                if card.id in ids:
                    card.suspended = False


class FakeCollection:
    def __init__(self):
        self.models = FakeModels()
        self.decks = FakeDecks()
        self.decks._col = self
        self.media = FakeMedia()
        self.notes = []
        self._next_id = 1
        self.sched = FakeSched(self)

    def new_note(self, model):
        return FakeNote(model)

    def add_note(self, note, deck_id):
        # Mirrors the real backend's card placement: a template's own `did`
        # wins over the deck id passed to add_note (that precedence is what
        # made synced cards land in Default when the notetype was pre-created
        # with a pinned deck); otherwise the passed deck id is used.
        note.id = self._next_id
        self._next_id += 1
        note.deck_id = deck_id
        note._cards = []
        for ord_, tmpl in enumerate(note.model.get("tmpls") or []):
            did = tmpl.get("did") or deck_id or note.model.get("did") or 1
            note._cards.append(FakeCard(self._next_id, did, ord=ord_))
            self._next_id += 1
        self.notes.append(note)

    def remove_cards(self, card_ids):
        ids = set(card_ids)
        for note in self.notes:
            note._cards = [c for c in note._cards if c.id not in ids]

    def remove_notes(self, note_ids):
        ids = set(note_ids)
        self.notes = [n for n in self.notes if n.id not in ids]

    def set_deck(self, card_ids, deck_id):
        for note in self.notes:
            for card in note._cards:
                if card.id in card_ids:
                    card.did = deck_id

    def find_cards(self, query):
        if query != "":
            raise AssertionError("unexpected card query %r" % query)
        return [card.id for note in self.notes for card in note._cards]

    def get_card(self, card_id):
        return next(card for note in self.notes for card in note._cards if card.id == card_id)

    def get_note(self, note_id):
        return next(n for n in self.notes if n.id == note_id)

    def update_note(self, note):
        note.updated = True

    def find_notes(self, query):
        if query.startswith("tag:"):
            tag = query[4:]
            if tag.endswith("*"):
                prefix = tag[:-1]
                return [n.id for n in self.notes if any(t.startswith(prefix) for t in n.tags)]
            return [n.id for n in self.notes if tag in n.tags]
        if query.startswith("guid:"):
            guid = query[5:]
            return [n.id for n in self.notes if n.guid == guid]
        raise AssertionError("unexpected query %r" % query)


class LegacyDetectionTests(unittest.TestCase):
    def _add_note(self, col, tags):
        model = col.models.new("genau.academy")
        note = col.new_note(model)
        note.tags = list(tags)
        col.add_note(note, 1)
        return note

    def test_clean_collection_has_no_legacy_data(self):
        col = FakeCollection()
        self.assertFalse(sync.has_legacy_data(col))
        self.assertEqual(sync._legacy_media_filenames(col), [])
        self.assertEqual(sync._legacy_deck_name_id_pairs(col), [])

    def test_legacy_notetype_is_detected(self):
        col = FakeCollection()
        model = col.models.new("LL Language Stories")
        col.models.add_dict(model)
        self.assertTrue(sync.has_legacy_data(col))

    def test_legacy_notetype_migration_is_idempotent(self):
        col = FakeCollection()
        model = col.models.new("LL Language Stories")
        col.models.add_dict(model)

        with mock.patch.object(col.models, "save", side_effect=AssertionError("save should not be called")):
            sync.migrate_notetype(col)

        self.assertIsNone(col.models.by_name("LL Language Stories"))
        self.assertFalse(sync.has_legacy_data(col))

    def test_legacy_deck_is_detected(self):
        col = FakeCollection()
        deck_id = col.decks.id("Language Skill Up::German")
        self.assertTrue(sync.has_legacy_data(col))
        self.assertEqual(
            sync._legacy_deck_name_id_pairs(col),
            [("Language Skill Up::German", deck_id)],
        )

    def test_legacy_deck_is_detected_with_object_results(self):
        col = FakeCollection()
        col.decks.object_results = True
        deck_id = col.decks.id("Language Skill Up::German")
        self.assertTrue(sync.has_legacy_data(col))
        self.assertEqual(
            sync._legacy_deck_name_id_pairs(col),
            [("Language Skill Up::German", deck_id)],
        )

    def test_deck_name_id_pairs_accept_mixed_and_empty_results(self):
        entries = [
            FakeDeckNameId("Language Skill Up::German", 1),
            ("Other::Deck", 2),
        ]
        self.assertEqual(
            sync._deck_name_id_pairs(entries),
            [("Language Skill Up::German", 1), ("Other::Deck", 2)],
        )
        self.assertEqual(sync._deck_name_id_pairs([]), [])

    def test_clean_collection_with_object_results_has_no_legacy_data(self):
        col = FakeCollection()
        col.decks.object_results = True
        self.assertEqual(
            sync._deck_name_id_pairs(col.decks.all_names_and_ids()), []
        )
        self.assertFalse(sync.has_legacy_data(col))
        self.assertEqual(sync._legacy_deck_name_id_pairs(col), [])

    def test_legacy_tag_is_detected(self):
        col = FakeCollection()
        self._add_note(col, ["lls_w1"])
        self.assertTrue(sync.has_legacy_data(col))

    def test_legacy_media_is_detected(self):
        col = FakeCollection()
        col.media.files["lls_b.mp3"] = b"b"
        col.media.files["lls_a.mp3"] = b"a"
        col.media.files["other.mp3"] = b"other"
        with open(os.path.join(col.media.dir(), "lls_disk.mp3"), "wb") as f:
            f.write(b"disk")
        self.assertTrue(sync.has_legacy_data(col))
        self.assertEqual(
            sync._legacy_media_filenames(col),
            ["lls_a.mp3", "lls_b.mp3", "lls_disk.mp3"],
        )

    def test_detection_does_not_mutate_collection(self):
        col = FakeCollection()
        col.decks.id("Language Skill Up::German")
        model = col.models.new("LL Language Stories")
        col.models.add_dict(model)
        self._add_note(col, ["lls_w1"])
        col.media.files["lls_w1.mp3"] = b"old"
        before_decks = dict(col.decks.names)
        before_files = dict(col.media.files)
        before_models = set(col.models.models)
        before_tags = [list(note.tags) for note in col.notes]

        self.assertTrue(sync.has_legacy_data(col))
        sync._legacy_media_filenames(col)
        sync._legacy_deck_name_id_pairs(col)

        self.assertEqual(col.decks.names, before_decks)
        self.assertEqual(col.media.files, before_files)
        self.assertEqual(set(col.models.models), before_models)
        self.assertEqual([list(note.tags) for note in col.notes], before_tags)
        self.assertEqual(col.media.trashed, [])


class MediaMigrationTests(unittest.TestCase):
    def _collection_with_legacy_note(self):
        col = FakeCollection()
        model = col.models.new("genau.academy")
        for name in sync.FIELD_NAMES:
            col.models.add_field(model, col.models.new_field(name))
        col.models.add_dict(model)
        note = col.new_note(model)
        note.tags = ["lls_w1"]
        note["Audio"] = "lls_keep [sound:lls_w1.mp3]"
        col.add_note(note, 1)
        return col

    def test_legacy_media_is_copied_without_deleting_old(self):
        col = self._collection_with_legacy_note()
        col.media.files["lls_w1.mp3"] = b"old audio"
        media_dir = col.media.dir()

        sync.migrate_notes_and_media(col)

        with open(os.path.join(media_dir, "lls_w1.mp3"), "rb") as f:
            self.assertEqual(f.read(), b"old audio")
        with open(os.path.join(media_dir, "ga_w1.mp3"), "rb") as f:
            self.assertEqual(f.read(), b"old audio")
        self.assertEqual(col.media.files["lls_w1.mp3"], b"old audio")
        self.assertEqual(col.media.files["ga_w1.mp3"], b"old audio")
        self.assertEqual(col.notes[0].tags, ["ga_w1"])
        self.assertEqual(col.notes[0]["Audio"], "lls_keep [sound:ga_w1.mp3]")

    def test_existing_destination_is_not_overwritten(self):
        col = self._collection_with_legacy_note()
        col.media.files["lls_w1.mp3"] = b"old audio"
        col.media.files["ga_w1.mp3"] = b"existing audio"
        col.media.dir()

        # Model a DB-only have(): the destination exists on disk but is not
        # tracked by the media database.
        with mock.patch.object(col.media, "have", return_value=False):
            sync.migrate_notes_and_media(col)

        self.assertEqual(col.media.files["ga_w1.mp3"], b"existing audio")
        self.assertNotIn("ga_w1_2.mp3", col.media.files)
        self.assertEqual(col.media.files["lls_w1.mp3"], b"old audio")
        with open(os.path.join(col.media.dir(), "ga_w1.mp3"), "rb") as f:
            self.assertEqual(f.read(), b"existing audio")

    def test_media_migration_uses_public_2_1_50_surface(self):
        col = self._collection_with_legacy_note()
        delegate = col.media
        delegate.files["lls_w1.mp3"] = b"old audio"
        delegate.dir()

        class PublicOnlyMedia:
            def dir(self):
                return delegate.dir()

            def have(self, filename):
                return delegate.have(filename)

            def write_data(self, filename, data):
                return delegate.write_data(filename, data)

        # No files()/read_data() or files compatibility dict is exposed.
        col.media = PublicOnlyMedia()
        sync.migrate_notes_and_media(col)

        self.assertEqual(delegate.files["ga_w1.mp3"], b"old audio")
        self.assertEqual(delegate.files["lls_w1.mp3"], b"old audio")

    def test_migrate_notes_and_media_wrapper_preserves_order(self):
        col = FakeCollection()
        calls = []
        with mock.patch.object(
            sync, "migrate_notes", create=True,
            side_effect=lambda _col: calls.append("notes"),
        ), mock.patch.object(
            sync, "migrate_media", create=True,
            side_effect=lambda _col: calls.append("media"),
        ):
            sync.migrate_notes_and_media(col)
        self.assertEqual(calls, ["notes", "media"])


class SyncCoreTests(unittest.TestCase):
    def test_note_shape_matches_apkg_export(self):
        col = FakeCollection()
        result = sync.sync_collection(col, make_payload())
        self.assertEqual(result["added"], 2)
        self.assertEqual(result["updated"], 0)
        self.assertEqual(result["already_present"], 0)
        self.assertEqual(result["skipped_audio"], 0)
        self.assertEqual(result["deck"], "genau.academy::German::2026-11-09")
        # Deck created with the server-returned dated name.
        self.assertIn("genau.academy::German::2026-11-09", col.decks.names)
        # Model ensured with the export's name, five fields, two templates.
        model = col.models.by_name("genau.academy")
        self.assertIsNotNone(model)
        self.assertEqual([f["name"] for f in model["flds"]], sync.FIELD_NAMES)
        self.assertEqual(len(model["tmpls"]), 2)
        # anki-card-front-context: sentence on each front, audio only on backs.
        self.assertEqual(model["tmpls"][0]["qfmt"], "{{Translation}}<br><em>{{SentenceTrans}}</em>")
        self.assertEqual(model["tmpls"][0]["afmt"], '{{FrontSide}}<hr id="answer">{{Word}}<br><em>{{SentenceTarget}}</em>{{Audio}}')
        self.assertEqual(model["tmpls"][1]["qfmt"], "{{Word}}<br><em>{{SentenceTarget}}</em>")
        self.assertEqual(model["tmpls"][1]["afmt"], '{{FrontSide}}<hr id="answer">{{Translation}}<br><em>{{SentenceTrans}}</em>{{Audio}}')
        for tmpl in model["tmpls"]:
            if tmpl["qfmt"]:
                self.assertNotIn("{{Audio}}", tmpl["qfmt"], "audio must be only on the answer side")
            self.assertIn("{{Audio}}", tmpl["afmt"])
        # Note fields: five fields with escaping, the per-entry tag, the guid.
        w1 = next(n for n in col.notes if "ga_w1" in n.tags)
        fields = dict(zip(sync.FIELD_NAMES, w1.fields))
        self.assertEqual(fields["Word"], "der Arzt")
        self.assertEqual(fields["Translation"], "doctor")
        self.assertEqual(fields["SentenceTarget"], "Ich gehe zum Arzt.")
        self.assertEqual(fields["SentenceTrans"], "I go to the doctor.")
        self.assertEqual(fields["Audio"], "[sound:ga_w1.mp3]")
        self.assertEqual(w1.tags, ["ga_w1"])
        self.assertEqual(w1.guid, sync.note_guid("der Arzt"))
        # guid parity formula: ga- + sha1 of the export's JSON payload.
        expected = "ga-" + hashlib.sha1(
            json.dumps(["ga-glossary", 1700000000001, "der Arzt"], separators=(",", ":")).encode()
        ).hexdigest()
        self.assertEqual(w1.guid, expected)
        # Audio stored under the export's media name; w2 (no sentence) has none.
        self.assertEqual(col.media.files["ga_w1.mp3"], b"\x01\x02\x03\x04")
        w2 = next(n for n in col.notes if "ga_w2" in n.tags)
        self.assertEqual(dict(zip(sync.FIELD_NAMES, w2.fields))["Audio"], "")

    def test_escape_field(self):
        self.assertEqual(sync.escape_field("a\nb\x1fc"), "a<br>b c")
        self.assertEqual(sync.escape_field(None), "")

    # owasp-audit L2: same escaping as the server's escapeField — HTML
    # entities (& first), [sound: neutralised, then \n -> <br>.
    EVIL = "<img src=x onerror=alert(1)> & \"q\" 'a' [sound:evil.mp3] [SOUND:x.mp3]"
    EVIL_ESCAPED = "&lt;img src=x onerror=alert(1)&gt; &amp; &quot;q&quot; &#x27;a&#x27; [sound&#58;evil.mp3] [SOUND&#58;x.mp3]"

    def test_escape_field_html_escapes_and_neutralises_sound_tags(self):
        self.assertEqual(sync.escape_field(self.EVIL), self.EVIL_ESCAPED)
        self.assertEqual(sync.escape_field("&lt;"), "&amp;lt;")
        self.assertEqual(sync.escape_field("<b>x</b>\n[sound:a.mp3]"), "&lt;b&gt;x&lt;/b&gt;<br>[sound&#58;a.mp3]")

    def test_text_fields_are_escaped_but_audio_keeps_its_sound_tag(self):
        entries = [{
            "id": "w1",
            "word": self.EVIL + "\nZeile2",
            "translation": self.EVIL,
            "sentenceTarget": "Ich " + self.EVIL + ".\nZwei",
            "sentenceTrans": self.EVIL,
            "audioBase64": base64.b64encode(b"\x01").decode(),
        }]
        col = FakeCollection()
        sync.sync_collection(col, make_payload(entries))
        fields = dict(zip(sync.FIELD_NAMES, col.notes[0].fields))
        self.assertEqual(fields["Word"], self.EVIL_ESCAPED + "<br>Zeile2")
        self.assertEqual(fields["Translation"], self.EVIL_ESCAPED)
        self.assertEqual(fields["SentenceTarget"], "Ich " + self.EVIL_ESCAPED + ".<br>Zwei")
        self.assertEqual(fields["SentenceTrans"], self.EVIL_ESCAPED)
        self.assertEqual(fields["Audio"], "[sound:ga_w1.mp3]")

    def test_resync_updates_instead_of_duplicating(self):
        col = FakeCollection()
        sync.sync_collection(col, make_payload())
        self.assertEqual(len(col.notes), 2)
        changed = make_payload()
        changed["entries"][0]["sentenceTrans"] = "I am going to the doctor."
        result = sync.sync_collection(col, changed)
        self.assertEqual(result["added"], 0)
        self.assertEqual(result["updated"], 2)
        self.assertEqual(len(col.notes), 2)  # no duplicates
        w1 = next(n for n in col.notes if "ga_w1" in n.tags)
        self.assertEqual(dict(zip(sync.FIELD_NAMES, w1.fields))["SentenceTrans"], "I am going to the doctor.")
        self.assertTrue(getattr(w1, "updated", False))

    def test_apkg_imported_note_counts_as_already_present_and_is_untouched(self):
        col = FakeCollection()
        # Simulate a note imported earlier via .apkg: same guid, no ga_ tag.
        # (The model exists because the .apkg import created it.)
        model = col.models.new("genau.academy")
        for name in sync.FIELD_NAMES:
            col.models.add_field(model, col.models.new_field(name))
        col.models.add_dict(model)
        imported = FakeNote(col.models.by_name("genau.academy"))
        imported.guid = sync.note_guid("der Arzt")
        imported.fields[0] = "der Arzt"
        col.add_note(imported, 1)
        result = sync.sync_collection(col, make_payload())
        self.assertEqual(result["already_present"], 1)
        self.assertEqual(result["added"], 1)  # only w2 is new
        self.assertEqual(result["updated"], 0)
        self.assertNotIn("ga_w1", imported.tags)  # never claimed
        self.assertEqual(len(col.notes), 2)  # nothing duplicated

    def test_missing_audio_is_counted_but_the_note_lands(self):
        col = FakeCollection()
        entries = make_entries()
        entries[0]["audioBase64"] = None  # synthesis failed server-side
        entries[0]["sentenceTarget"] = "Ich gehe zum Arzt."
        result = sync.sync_collection(col, make_payload(entries))
        self.assertEqual(result["added"], 2)
        self.assertEqual(result["skipped_audio"], 1)
        w1 = next(n for n in col.notes if "ga_w1" in n.tags)
        self.assertEqual(dict(zip(sync.FIELD_NAMES, w1.fields))["Audio"], "")
        self.assertNotIn("ga_w1.mp3", col.media.files)

    def test_empty_glossary_creates_no_deck(self):
        col = FakeCollection()
        result = sync.sync_collection(col, make_payload([]))
        self.assertEqual(result["total"], 0)
        self.assertEqual(result["deck"], "genau.academy::German::2026-11-09")
        self.assertEqual(col.decks.names, {})  # no deck created
        self.assertIsNone(col.models.by_name("genau.academy"))  # no model either


    # --- anki-card-front-context: existing notetypes are upgraded in place ---

    OLD_TEMPLATES = [
        {"Name": "Translation → DE", "Front": "{{Translation}}",
         "Back": '{{FrontSide}}<hr id="answer">{{Word}}{{Audio}}{{SentenceTarget}}'},
        {"Name": "DE → Translation", "Front": "{{Word}}{{Audio}}",
         "Back": '{{FrontSide}}<hr id="answer">{{Translation}}{{SentenceTarget}}{{SentenceTrans}}'},
    ]

    def _old_model(self, col, field_names=None):
        # A notetype as the pre-2026-11-07 releases created it.
        model = col.models.new("genau.academy")
        for name in (field_names if field_names is not None else sync.FIELD_NAMES):
            col.models.add_field(model, col.models.new_field(name))
        for tmpl in self.OLD_TEMPLATES:
            t = col.models.new_template(tmpl["Name"])
            t["qfmt"] = tmpl["Front"]
            t["afmt"] = tmpl["Back"]
            col.models.add_template(model, t)
        model["css"] = "old css"
        col.models.add_dict(model)
        return col.models.by_name("genau.academy")

    def test_existing_old_notetype_is_upgraded_to_current_templates(self):
        col = FakeCollection()
        self._old_model(col)
        sync.sync_collection(col, make_payload())
        model = col.models.by_name("genau.academy")
        for want, got in zip(sync.CARD_TEMPLATES, model["tmpls"]):
            self.assertEqual(got["qfmt"], want["Front"])
            self.assertEqual(got["afmt"], want["Back"])
        self.assertGreaterEqual(getattr(col.models, "saved", 0), 1)  # persisted
        self.assertEqual(len(col.notes), 2)  # notes still sync normally

    def test_upgrade_adds_missing_fields_and_keeps_extra_ones(self):
        col = FakeCollection()
        self._old_model(col, field_names=["German", "Translation", "Audio"])  # missing the sentence fields
        model = col.models.by_name("genau.academy")
        col.models.add_field(model, col.models.new_field("MyCustomField"))
        col.models.update_dict(model)
        sync.sync_collection(col, make_payload())
        names = [f["name"] for f in col.models.by_name("genau.academy")["flds"]]
        for name in sync.FIELD_NAMES:
            self.assertIn(name, names)
        self.assertIn("MyCustomField", names)  # user-added field survives

    def test_current_notetype_is_not_rewritten(self):
        col = FakeCollection()
        sync.sync_collection(col, make_payload())  # creates the current model
        saved_after_first = getattr(col.models, "saved", 0)
        sync.sync_collection(col, make_payload())  # second sync: nothing to change
        self.assertEqual(getattr(col.models, "saved", 0), saved_after_first)

    # --- target-language-beta: language-neutral field names ---

    def test_legacy_notetype_fields_and_templates_are_renamed_in_place(self):
        col = FakeCollection()
        # A notetype exactly as the pre-rename add-on/.apkg created it.
        self._old_model(col, field_names=["German", "Translation", "SentenceDe", "SentenceTrans", "Audio"])
        sync.sync_collection(col, make_payload())
        model = col.models.by_name("genau.academy")
        names = [f["name"] for f in model["flds"]]
        self.assertEqual(names, ["Word", "Translation", "SentenceTarget", "SentenceTrans", "Audio"])
        self.assertNotIn("German", names)
        self.assertNotIn("SentenceDe", names)
        tmpl_names = [t["name"] for t in model["tmpls"]]
        self.assertEqual(tmpl_names, ["Translation → Target", "Target → Translation"])
        for want, got in zip(sync.CARD_TEMPLATES, model["tmpls"]):
            self.assertEqual(got["qfmt"], want["Front"])
            self.assertEqual(got["afmt"], want["Back"])
        # Notes sync into the renamed fields (same ords — no data movement).
        w1 = next(n for n in col.notes if "ga_w1" in n.tags)
        fields = dict(zip(names, w1.fields))
        self.assertEqual(fields["Word"], "der Arzt")
        self.assertEqual(fields["SentenceTarget"], "Ich gehe zum Arzt.")
        self.assertEqual(w1.guid, sync.note_guid("der Arzt"))  # guid unchanged

    def test_legacy_payload_aliases_german_sentenceDe_are_accepted(self):
        col = FakeCollection()
        entries = [
            {"id": "w9", "german": "il conto", "translation": "bill",
             "sentenceDe": "Il conto è salato.", "sentenceTrans": "The bill is high.",
             "audioBase64": None},
        ]
        result = sync.sync_collection(col, make_payload(entries))
        self.assertEqual(result["added"], 1)
        w9 = next(n for n in col.notes if "ga_w9" in n.tags)
        fields = dict(zip(sync.FIELD_NAMES, w9.fields))
        self.assertEqual(fields["Word"], "il conto")
        self.assertEqual(fields["SentenceTarget"], "Il conto è salato.")
        self.assertEqual(w9.guid, sync.note_guid("il conto"))
        self.assertEqual(result["skipped_audio"], 1)  # sentence present, audio null
    def _pin_model_to_default(self, col):
        # A notetype that already exists with its templates pinned to Default
        # (as Anki's own GUI creates it, or an .apkg import with an absent deck).
        model = col.models.new("genau.academy")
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

    def test_cards_land_in_payload_deck_even_when_model_is_pinned_to_default(self):
        # Regression (anki-sync-deck-progress): with the notetype pre-existing
        # and template did set, add_note alone would place the cards in
        # Default; the sync must move them into the dated payload deck.
        col = FakeCollection()
        self._pin_model_to_default(col)
        result = sync.sync_collection(col, make_payload())
        self.assertEqual(result["added"], 2)
        deck_id = col.decks.names["genau.academy::German::2026-11-09"]
        for note in col.notes:
            self.assertTrue(note._cards)
            for card in note.cards():
                self.assertEqual(card.did, deck_id)

    def test_resync_moves_misplaced_cards_into_the_payload_deck(self):
        col = FakeCollection()
        self._pin_model_to_default(col)
        sync.sync_collection(col, make_payload())
        # Simulate the old bug's leftovers: cards sitting in Default (did 1).
        for note in col.notes:
            for card in note._cards:
                card.did = 1
        result = sync.sync_collection(col, make_payload())
        self.assertEqual(result["updated"], 2)
        deck_id = col.decks.names["genau.academy::German::2026-11-09"]
        for note in col.notes:
            for card in note.cards():
                self.assertEqual(card.did, deck_id)

    def test_model_created_by_sync_is_pinned_to_the_payload_deck(self):
        col = FakeCollection()
        sync.sync_collection(col, make_payload())
        deck_id = col.decks.names["genau.academy::German::2026-11-09"]
        model = col.models.by_name("genau.academy")
        self.assertEqual(model["did"], deck_id)
        for tmpl in model["tmpls"]:
            self.assertEqual(tmpl["did"], deck_id)

    def test_apkg_imported_note_is_never_moved(self):
        col = FakeCollection()
        self._pin_model_to_default(col)
        imported = FakeNote(col.models.by_name("genau.academy"))
        imported.guid = sync.note_guid("der Arzt")
        imported.fields[0] = "der Arzt"
        col.add_note(imported, 1)
        result = sync.sync_collection(col, make_payload())
        self.assertEqual(result["already_present"], 1)
        self.assertEqual(result["added"], 1)
        for card in imported.cards():
            self.assertEqual(card.did, 1)  # untouched, still in Default

    def test_on_progress_fires_once_per_entry_with_running_done(self):
        col = FakeCollection()
        calls = []
        sync.sync_collection(col, make_payload(), on_progress=lambda done, total: calls.append((done, total)))
        self.assertEqual(calls, [(1, 2), (2, 2)])

    def test_guid_lookup_uses_the_db_proxy_when_present(self):
        # Real collections have no `guid:` search key; the lookup must go
        # through col.db.scalar (read-only). Fake collections answer find_notes.
        class FakeDb:
            def __init__(self):
                self.queries = []

            def scalar(self, sql, *args):
                self.queries.append((sql, args))
                return 42 if args[0] == "ga-known" else None

        class ColWithDb(FakeCollection):
            def __init__(self):
                super().__init__()
                self.db = FakeDb()

        col = ColWithDb()
        self.assertEqual(sync.find_note_ids_by_guid(col, "ga-known"), [42])
        self.assertEqual(sync.find_note_ids_by_guid(col, "ga-other"), [])
        self.assertEqual(col.db.queries[0][0], "SELECT id FROM notes WHERE guid = ?")
        # without a db (the plain fake), the search fallback is used
        self.assertEqual(sync.find_note_ids_by_guid(FakeCollection(), "ga-x"), [])




class NotesFirstWriteTests(unittest.TestCase):
    """notes-first-audio (add-on task 2): the write loop split into a text-only
    phase (sync_notes) and an audio phase (sync_audio). sync_collection keeps its
    inline behavior for old servers; the two new functions must produce the same
    note shape and never touch audio they were not asked to write."""

    def test_sync_notes_matches_sync_collection_fields_without_audio(self):
        inline_col = FakeCollection()
        sync.sync_collection(inline_col, make_payload())
        col = FakeCollection()
        out = sync.sync_notes(col, make_payload())
        self.assertEqual(out["result"]["added"], 2)
        self.assertEqual(out["result"]["updated"], 0)
        self.assertEqual(out["result"]["already_present"], 0)
        self.assertEqual(len(col.notes), 2)
        for new, old in zip(col.notes, inline_col.notes):
            # same word, deck, guid and tag as the inline path
            self.assertEqual(new.fields[:4], old.fields[:4])
            self.assertEqual(new.guid, old.guid)
            self.assertEqual(new.tags, old.tags)
            self.assertEqual(new.deck_id, old.deck_id)
            # …but the Audio field is empty and no media was written
            self.assertEqual(new.fields[4], "")
        self.assertEqual(col.media.files, {})
        # only the entry with a sentence needs audio (w2 has none)
        self.assertEqual(out["need_audio"], ["w1"])

    def test_sync_notes_is_idempotent_and_keeps_existing_audio_untouched(self):
        col = FakeCollection()
        sync.sync_notes(col, make_payload())
        payload = make_payload()
        sync.sync_audio(col, payload, {"w1": base64.b64encode(b"\x01\x02\x03\x04").decode()}, ["w1"])
        self.assertEqual(col.notes[0].fields[4], "[sound:ga_w1.mp3]")
        out = sync.sync_notes(col, payload)
        self.assertEqual(len(col.notes), 2)  # no duplicate
        self.assertEqual(out["result"]["updated"], 2)
        self.assertEqual(col.notes[0].fields[4], "[sound:ga_w1.mp3]")
        # everything has audio now, so nothing is requested again
        self.assertEqual(out["need_audio"], [])
        # …unless the user ticked "regenerate all audio"
        again = sync.sync_notes(col, payload, regenerate_audio=True)
        self.assertEqual(again["need_audio"], ["w1"])

    def test_sync_notes_resumes_missing_media_after_an_interruption(self):
        col = FakeCollection()
        sync.sync_notes(col, make_payload())
        # the sync "dies" before any audio arrived; the note exists, no media
        self.assertFalse(col.media.have("ga_w1.mp3"))
        out = sync.sync_notes(col, make_payload())
        self.assertEqual(out["need_audio"], ["w1"])
        # media written but field lost (a half-finished audio write) → still needed
        col.media.write_data("ga_w1.mp3", b"\x01")
        out2 = sync.sync_notes(col, make_payload())
        self.assertEqual(out2["need_audio"], [])

    def test_sync_notes_counts_invalid_ids_and_updates_text_only(self):
        col = FakeCollection()
        sync.sync_notes(col, make_payload())
        payload = make_payload([
            {"id": "../evil", "word": "boese", "translation": "bad",
             "sentenceTarget": "x", "sentenceTrans": "x", "audioBase64": None},
            {"id": "w1", "word": "der Arzt (neu)", "translation": "doctor",
             "sentenceTarget": "Ich gehe zum Arzt.", "sentenceTrans": "I go to the doctor.",
             "audioBase64": None},
        ])
        out = sync.sync_notes(col, payload)
        self.assertEqual(out["result"]["skipped_invalid"], 1)
        self.assertEqual(out["result"]["updated"], 1)
        self.assertEqual(col.notes[0].fields[0], "der Arzt (neu)")
        # still no media on disk, so its audio is still requested
        self.assertEqual(out["need_audio"], ["w1"])

    def test_sync_audio_writes_media_and_the_audio_field(self):
        col = FakeCollection()
        payload = make_payload()
        sync.sync_notes(col, payload)
        calls = []
        b64 = base64.b64encode(b"\x01\x02\x03\x04").decode()
        out = sync.sync_audio(col, payload, {"w1": b64}, ["w1"],
                              on_progress=lambda d, t: calls.append((d, t)))
        self.assertEqual(out, {"written": 1, "skipped": 0})
        self.assertEqual(col.notes[0].fields[4], "[sound:ga_w1.mp3]")
        self.assertEqual(col.media.files["ga_w1.mp3"], b"\x01\x02\x03\x04")
        self.assertTrue(getattr(col.notes[0], "updated", False))
        self.assertEqual(calls, [(1, 1)])

    def test_sync_audio_skips_missing_audio_unknown_and_invalid_ids(self):
        col = FakeCollection()
        payload = make_payload()
        sync.sync_notes(col, payload)
        b64 = base64.b64encode(b"\x01").decode()
        out = sync.sync_audio(col, payload, {"gone": b64}, ["w1", "../evil", "gone"])
        self.assertEqual(out, {"written": 0, "skipped": 3})
        self.assertEqual(col.media.files, {})
        self.assertEqual(col.notes[0].fields[4], "")

    def test_sync_audio_replaces_existing_media_through_the_media_api(self):
        col = FakeCollection()
        payload = make_payload()
        sync.sync_notes(col, payload)
        sync.sync_audio(col, payload, {"w1": base64.b64encode(b"\x01").decode()}, ["w1"])
        sync.sync_audio(col, payload, {"w1": base64.b64encode(b"\x02").decode()}, ["w1"])
        self.assertEqual(col.media.files["ga_w1.mp3"], b"\x02")
        self.assertIn("ga_w1.mp3", col.media.trashed)


class PullTests(unittest.TestCase):
    def test_pull_sends_bearer_and_parses_payload(self):
        seen = {}

        class FakeRes(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        def opener(req, timeout=None):
            seen["auth"] = req.get_header("Authorization")
            seen["url"] = req.full_url
            return FakeRes(json.dumps(make_payload()).encode())

        payload = sync.pull("https://app.example.com/", "ga_live_secret", opener=opener)
        self.assertEqual(seen["url"], "https://app.example.com/api/anki-sync/glossary")
        self.assertEqual(seen["auth"], "Bearer ga_live_secret")
        self.assertEqual(payload["deck"], "genau.academy::German::2026-11-09")
        self.assertEqual(len(payload["entries"]), 2)

    def test_pull_401_maps_to_token_invalid(self):
        def opener(req, timeout=None):
            raise urllib.error.HTTPError(
                req.full_url, 401, "Unauthorized", {}, io.BytesIO(b'{"error":{"code":"ANKI_SYNC_TOKEN_INVALID"}}')
            )

        with self.assertRaises(sync.TokenInvalidError) as ctx:
            sync.pull("https://app.example.com", "ga_live_revoked", opener=opener)
        self.assertIn("generate a new one in Settings", str(ctx.exception))

    def test_pull_other_http_error_is_a_sync_error(self):
        def opener(req, timeout=None):
            raise urllib.error.HTTPError(req.full_url, 500, "boom", {}, io.BytesIO(b"x"))

        with self.assertRaises(sync.SyncError) as ctx:
            sync.pull("https://app.example.com", "ga_live_x", opener=opener)
        self.assertIn("HTTP 500", str(ctx.exception))

    def test_pull_426_with_outdated_code_raises_addon_outdated_with_server_message(self):
        # anki-sync-version-gate: the server refuses outdated add-ons with 426 +
        # {"error":{"code":"ANKI_SYNC_ADDON_OUTDATED","message":"..."}} — the new
        # add-on shows that message; old add-ons never parse the body at all.
        body = json.dumps({"error": {"code": "ANKI_SYNC_ADDON_OUTDATED",
                                     "message": "Update the add-on to 1.2.0 first."}}).encode()

        def opener(req, timeout=None):
            raise urllib.error.HTTPError(req.full_url, 426, "Upgrade Required", {}, io.BytesIO(body))

        with self.assertRaises(sync.AddonOutdatedError) as ctx:
            sync.pull("https://app.example.com", "ga_live_x", opener=opener)
        self.assertIsInstance(ctx.exception, sync.SyncError)
        self.assertIn("Update the add-on to 1.2.0 first.", str(ctx.exception))

    def test_pull_426_with_unparseable_body_uses_builtin_message(self):
        def opener(req, timeout=None):
            raise urllib.error.HTTPError(req.full_url, 426, "Upgrade Required", {}, io.BytesIO(b"<html>"))

        with self.assertRaises(sync.AddonOutdatedError) as ctx:
            sync.pull("https://app.example.com", "ga_live_x", opener=opener)
        self.assertIn("outdated", str(ctx.exception))

    def test_pull_outdated_code_wins_on_any_status(self):
        # The code in the body, not the status, identifies the refusal.
        body = json.dumps({"error": {"code": "ANKI_SYNC_ADDON_OUTDATED", "message": "nope"}}).encode()

        def opener(req, timeout=None):
            raise urllib.error.HTTPError(req.full_url, 409, "Conflict", {}, io.BytesIO(body))

        with self.assertRaises(sync.AddonOutdatedError):
            sync.pull("https://app.example.com", "ga_live_x", opener=opener)

    def test_pull_other_error_code_in_body_stays_a_plain_http_error(self):
        body = json.dumps({"error": {"code": "SHARED_BUDGET_EXCEEDED", "message": "budget"}}).encode()

        def opener(req, timeout=None):
            raise urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", {}, io.BytesIO(body))

        with self.assertRaises(sync.SyncError) as ctx:
            sync.pull("https://app.example.com", "ga_live_x", opener=opener)
        self.assertNotIsInstance(ctx.exception, sync.AddonOutdatedError)
        self.assertIn("HTTP 429", str(ctx.exception))

    def test_pull_unreachable(self):
        def opener(req, timeout=None):
            raise urllib.error.URLError("connection refused")

        with self.assertRaises(sync.SyncError) as ctx:
            sync.pull("https://down.example.com", "ga_live_x", opener=opener)
        self.assertIn("Could not reach the server", str(ctx.exception))

    def test_pull_sends_offset_and_limit(self):
        seen = {}

        class FakeRes(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        def opener(req, timeout=None):
            seen["url"] = req.full_url
            return FakeRes(json.dumps({"total": 5, "entries": []}).encode())

        sync.pull("https://app.example.com", "t", opener=opener, offset=10, limit=5)
        self.assertEqual(seen["url"], "https://app.example.com/api/anki-sync/glossary?offset=10&limit=5")



class PullAudioTests(unittest.TestCase):
    """notes-first-audio (add-on task 3): the batched POST that fetches audio for
    the notes the first phase wrote. Ids only — the add-on never sends sentence
    text — and the response is {id: base64} for the ids that have audio."""

    class _Res(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def _capture(self, payload=None, status=None, headers=None):
        seen = {}

        def opener(req, timeout=None):
            seen["method"] = req.get_method()
            seen["url"] = req.full_url
            seen["headers"] = {k.lower(): v for k, v in req.header_items()}
            raw = req.data
            seen["body"] = json.loads(raw.decode("utf-8")) if raw else None
            if status is not None:
                raise urllib.error.HTTPError(req.full_url, status, "err", {}, io.BytesIO(json.dumps(payload or {}).encode()))
            return self._Res(json.dumps(payload or {}).encode())

        return opener, seen

    def test_pull_audio_posts_a_json_batch_and_maps_the_audio(self):
        b64 = base64.b64encode(b"\x01\x02").decode()
        opener, seen = self._capture({"entries": [
            {"id": "w1", "audioBase64": None},
            {"id": "w2", "audioBase64": b64},
        ]})
        out = sync.pull_audio("https://app.example.com/", "ga_live_secret", ["w1", "w2"],
                              opener=opener, set_id="s1", speed=1.2, force=True,
                              addon_version="1.4.0")
        self.assertEqual(seen["method"], "POST")
        self.assertEqual(seen["url"], "https://app.example.com/api/anki-sync/audio")
        self.assertEqual(seen["headers"]["authorization"], "Bearer ga_live_secret")
        self.assertEqual(seen["headers"]["content-type"], "application/json")
        self.assertEqual(seen["headers"]["x-ga-addon-version"], "1.4.0")
        self.assertEqual(seen["body"], {"ids": ["w1", "w2"], "set": "s1", "speed": 1.2, "force": True})
        self.assertEqual(out, {"w2": b64})

    def test_pull_audio_omits_absent_params(self):
        opener, seen = self._capture({"entries": []})
        out = sync.pull_audio("https://app.example.com", "t", ["w1"], opener=opener)
        self.assertEqual(seen["body"], {"ids": ["w1"]})
        self.assertNotIn("x-ga-addon-version", seen["headers"])
        self.assertEqual(out, {})

    def test_pull_audio_drops_invalid_ids_before_sending(self):
        opener, seen = self._capture({"entries": [{"id": "w1", "audioBase64": "QQ=="}]})
        sync.pull_audio("https://app.example.com", "t", ["w1", "../evil", "ok-id"], opener=opener)
        self.assertEqual(seen["body"]["ids"], ["w1", "ok-id"])

    def test_pull_audio_ignores_invalid_response_ids(self):
        opener, _ = self._capture({"entries": [
            {"id": "../evil", "audioBase64": "QQ=="},
            {"id": "w1", "audioBase64": "QQ=="},
            "not-a-dict",
        ]})
        out = sync.pull_audio("https://app.example.com", "t", ["w1"], opener=opener)
        self.assertEqual(out, {"w1": "QQ=="})

    def test_pull_audio_404_means_no_endpoint(self):
        opener, _ = self._capture(status=404)
        self.assertIsNone(sync.pull_audio("https://old.example.com", "t", ["w1"], opener=opener))

    def test_pull_audio_maps_auth_and_gate_errors(self):
        opener, _ = self._capture(status=401)
        with self.assertRaises(sync.TokenInvalidError):
            sync.pull_audio("https://app.example.com", "ga_live_bad", ["w1"], opener=opener)
        opener, _ = self._capture({"error": {"code": "ANKI_SYNC_ADDON_OUTDATED", "message": "update"}}, status=426)
        with self.assertRaises(sync.AddonOutdatedError):
            sync.pull_audio("https://app.example.com", "t", ["w1"], opener=opener)

    def test_pull_audio_unreachable(self):
        def opener(req, timeout=None):
            raise urllib.error.URLError("connection refused")

        with self.assertRaises(sync.SyncError) as ctx:
            sync.pull_audio("https://down.example.com", "t", ["w1"], opener=opener)
        self.assertIn("Could not reach the server", str(ctx.exception))

    def test_pull_audio_refuses_bad_batches_without_a_request(self):
        called = []

        def opener(req, timeout=None):
            called.append(req.full_url)
            return self._Res(b"{}")

        with self.assertRaises(sync.SyncError):
            sync.pull_audio("https://app.example.com", "t", [], opener=opener)
        with self.assertRaises(sync.SyncError):
            sync.pull_audio("https://app.example.com", "t", ["id-%d" % i for i in range(sync.AUDIO_BATCH + 1)], opener=opener)
        with self.assertRaises(sync.SyncError):
            sync.pull_audio("https://app.example.com", "t", ["../evil"], opener=opener)
        self.assertEqual(called, [])


class PullAllTests(unittest.TestCase):
    def _paged_opener(self, n, with_total=True):
        entries_all = [
            {"id": "w%d" % i, "word": "wort%d" % i, "translation": "t%d" % i,
             "sentenceTarget": "", "sentenceTrans": "", "audioBase64": None}
            for i in range(n)
        ]
        urls = []

        class FakeRes(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        def opener(req, timeout=None):
            from urllib.parse import urlparse, parse_qs
            urls.append(req.full_url)
            if not with_total:
                # A pre-paging server ignores offset/limit and returns everything.
                page = entries_all
            else:
                q = parse_qs(urlparse(req.full_url).query)
                offset = int(q.get("offset", ["0"])[0])
                limit = int(q.get("limit", ["50"])[0])
                page = entries_all[offset:offset + limit]
            body = {"lang": "en", "speed": 1.0, "deck": "genau.academy::German::2026-11-10",
                    "entries": page}
            if with_total:
                body["total"] = n
            return FakeRes(json.dumps(body).encode())

        return opener, urls, entries_all

    def test_pull_all_pages_until_total(self):
        opener, urls, entries_all = self._paged_opener(5)
        calls = []
        payload = sync.pull_all("https://app.example.com", "t", limit=2,
                                on_progress=lambda d, t: calls.append((d, t)), opener=opener)
        self.assertEqual([e["id"] for e in payload["entries"]], [e["id"] for e in entries_all])
        self.assertEqual(payload["total"], 5)
        self.assertEqual(payload["deck"], "genau.academy::German::2026-11-10")
        # notes-first-audio: progress fires per entry, not per page.
        self.assertEqual(calls, [(1, 5), (2, 5), (3, 5), (4, 5), (5, 5)])
        self.assertEqual(len(urls), 3)
        self.assertIn("offset=4&limit=2", urls[-1])

    def test_pull_all_stops_on_short_page(self):
        opener, urls, entries_all = self._paged_opener(3)
        payload = sync.pull_all("https://app.example.com", "t", limit=2, opener=opener)
        self.assertEqual(len(payload["entries"]), 3)
        self.assertEqual(len(urls), 2)  # page of 2 + short page of 1

    def test_pull_all_empty_glossary(self):
        opener, urls, _ = self._paged_opener(0)
        calls = []
        payload = sync.pull_all("https://app.example.com", "t", limit=50,
                                on_progress=lambda d, t: calls.append((d, t)), opener=opener)
        self.assertEqual(payload["entries"], [])
        self.assertEqual(payload["total"], 0)
        self.assertEqual(calls, [(0, 0)])
        self.assertEqual(len(urls), 1)

    def test_pull_all_old_server_without_total_is_single_shot(self):
        # A pre-paging server ignores the query params and returns everything
        # in one response without `total` — the add-on must treat it as done.
        opener, urls, entries_all = self._paged_opener(5, with_total=False)
        calls = []
        payload = sync.pull_all("https://app.example.com", "t", limit=2,
                                on_progress=lambda d, t: calls.append((d, t)), opener=opener)
        self.assertEqual(len(payload["entries"]), 5)
        self.assertNotIn("total", payload)
        self.assertEqual(calls, [(1, None), (2, None), (3, None), (4, None), (5, None)])
        self.assertEqual(len(urls), 1)

    def test_pull_sends_audio_param_only_when_text_only(self):
        # notes-first-audio: ?audio=0 asks the server for the text only.
        urls = []

        class FakeRes(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        def opener(req, timeout=None):
            urls.append(req.full_url)
            return FakeRes(json.dumps({"total": 1, "entries": []}).encode())

        sync.pull("https://app.example.com", "t", opener=opener)
        sync.pull("https://app.example.com", "t", opener=opener, offset=0, limit=200)
        sync.pull("https://app.example.com", "t", opener=opener, audio=False)
        sync.pull("https://app.example.com", "t", opener=opener, audio=False, offset=0, limit=200, force=True)
        self.assertEqual(urls[0], "https://app.example.com/api/anki-sync/glossary")
        self.assertNotIn("audio=", urls[1])
        self.assertEqual(urls[2], "https://app.example.com/api/anki-sync/glossary?audio=0")
        self.assertEqual(urls[3], "https://app.example.com/api/anki-sync/glossary?offset=0&limit=200&force=1&audio=0")

    def test_pull_all_page_limit_follows_the_mode(self):
        # notes-first-audio: text-only pulls page at 200 (the server's cap), the
        # inline/fallback mode keeps the historical 50.
        opener, urls, _ = self._paged_opener(1)
        sync.pull_all("https://app.example.com", "t", opener=opener)
        self.assertIn("limit=50", urls[0])
        self.assertNotIn("audio=", urls[0])
        opener, urls, _ = self._paged_opener(1)
        sync.pull_all("https://app.example.com", "t", opener=opener, audio=False)
        self.assertIn("limit=200", urls[0])
        self.assertIn("audio=0", urls[0])
        # an explicit limit still wins in text mode (tests and callsites rely on it)
        opener, urls, _ = self._paged_opener(1)
        sync.pull_all("https://app.example.com", "t", opener=opener, audio=False, limit=7)
        self.assertIn("limit=7", urls[0])

    def test_pull_all_propagates_token_error(self):
        def opener(req, timeout=None):
            raise urllib.error.HTTPError(req.full_url, 401, "Unauthorized", {}, io.BytesIO(b"{}"))

        with self.assertRaises(sync.TokenInvalidError):
            sync.pull_all("https://app.example.com", "ga_live_bad", opener=opener)

    def test_pull_all_propagates_outdated_error_after_first_page_only(self):
        # anki-sync-version-gate: a refused first page must not trigger more pages.
        urls = []
        body = json.dumps({"error": {"code": "ANKI_SYNC_ADDON_OUTDATED", "message": "update first"}}).encode()

        def opener(req, timeout=None):
            urls.append(req.full_url)
            raise urllib.error.HTTPError(req.full_url, 426, "Upgrade Required", {}, io.BytesIO(body))

        with self.assertRaises(sync.AddonOutdatedError):
            sync.pull_all("https://app.example.com", "t", limit=2, opener=opener)
        self.assertEqual(len(urls), 1)


class ResultMessageTests(unittest.TestCase):
    def test_result_message_points_at_a_re_run_when_audio_is_missing(self):
        # notes-first-audio (AC9): an interrupted sync still has all its notes;
        # the dialog says the missing audio is fetched by simply running it again.
        missing = {"decks": [{"deck": GLOBAL_DECK, "total": 3, "added": 2, "updated": 1,
                              "already_present": 0, "skipped_audio": 1, "skipped_invalid": 0}],
                   "failures": []}
        msg = sync.result_message(missing)
        self.assertIn("without audio", msg)
        self.assertIn("re-run the sync", msg)
        self.assertIn("nothing is ever deleted", msg)
        complete = {"decks": [{"deck": GLOBAL_DECK, "total": 3, "added": 0, "updated": 3,
                               "already_present": 0, "skipped_audio": 0, "skipped_invalid": 0}],
                    "failures": []}
        self.assertNotIn("re-run the sync", sync.result_message(complete))

    def test_result_message_has_counts_and_restart_note(self):
        result = {"deck": "genau.academy::German::2026-11-10", "total": 3,
                  "added": 1, "updated": 2, "already_present": 0, "skipped_audio": 1}
        msg = sync.result_message(result)
        # anki-sync-result-ui: short deck name, concise diff, no verbose breakdown
        self.assertIn("2026-11-10", msg)
        self.assertNotIn("genau.academy::German::", msg)
        self.assertIn("3 words", msg)
        self.assertIn("1 new", msg)
        self.assertIn("1 without audio", msg)
        # single deck: no <ul>, just inline counts
        self.assertNotIn("<ul>", msg)
        # the restart hint after install/update is on the sync result screen
        self.assertIn("restart Anki", msg)

    def test_result_message_multi_deck_uses_html_list(self):
        result = {
            "decks": [
                {"deck": "genau.academy::German::2026-11-10", "total": 3,
                 "added": 1, "updated": 2, "already_present": 0, "skipped_audio": 1},
                {"deck": "genau.academy::German::Travel", "total": 5,
                 "added": 0, "updated": 5, "already_present": 0, "skipped_audio": 0},
            ],
            "failures": [],
        }
        msg = sync.result_message(result)
        self.assertIn("<ul>", msg)
        self.assertIn("<li>", msg)
        self.assertIn("2026-11-10", msg)
        self.assertIn("Travel", msg)
        self.assertNotIn("genau.academy::German::", msg)
        # only notable diffs shown: "1 new" and "1 without audio" for deck 1,
        # just "5 words" for deck 2 (no added, no skipped audio)
        self.assertIn("1 new", msg)
        self.assertIn("1 without audio", msg)
        self.assertIn("5 words", msg)

    def test_empty_result_message_also_has_restart_note(self):
        msg = sync.result_message({"deck": "d", "total": 0, "added": 0, "updated": 0,
                                   "already_present": 0, "skipped_audio": 0})
        self.assertIn("Nothing to sync", msg)
        self.assertIn("restart Anki", msg)

    def test_default_config_points_at_the_production_url(self):
        with open(os.path.join(ADDON_DIR, "config.json"), encoding="utf-8") as f:
            config = json.load(f)
        self.assertEqual(config["serverUrl"], "https://llm-language-stories.beetal-bebop.ts.net/")
        self.assertEqual(config["token"], "")


if __name__ == "__main__":
    unittest.main()


class SyncOptionsTests(unittest.TestCase):
    """anki-sync-options: X-GA-Addon-Version on the pull, one-way cards."""

    def test_pull_sends_addon_version_header_when_given(self):
        seen = {}

        class FakeRes(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        def opener(req, timeout=None):
            seen["version"] = req.get_header("X-ga-addon-version")
            return FakeRes(json.dumps(make_payload()).encode())

        sync.pull("https://app.example.com", "ga_live_x", opener=opener, addon_version="1.0.0")
        self.assertEqual(seen["version"], "1.0.0")
        # Without the argument, no header is sent (old servers never see it).
        sync.pull("https://app.example.com", "ga_live_x", opener=opener)
        self.assertIsNone(seen["version"])

    def test_pull_all_forwards_addon_version_on_every_page(self):
        seen = []

        class FakeRes(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        pages = [
            {"lang": "en", "speed": 1.0, "deck": "d", "total": 3,
             "entries": make_entries()[:1]},
            {"lang": "en", "speed": 1.0, "deck": "d", "total": 3,
             "entries": make_entries()[1:]},
            {"lang": "en", "speed": 1.0, "deck": "d", "total": 3,
             "entries": make_entries()[:1]},
        ]

        def opener(req, timeout=None):
            seen.append(req.get_header("X-ga-addon-version"))
            return FakeRes(json.dumps(pages.pop(0)).encode())

        payload = sync.pull_all("https://app.example.com", "ga_live_x", limit=1, opener=opener, addon_version="1.0.0")
        self.assertEqual(seen, ["1.0.0", "1.0.0", "1.0.0"])
        self.assertEqual(payload["total"], 3)
        self.assertEqual(len(payload["entries"]), 3)

    def test_one_way_new_notes_get_only_the_ord0_card(self):
        col = FakeCollection()
        payload = dict(make_payload(), cards="one_way")
        result = sync.sync_collection(col, payload)
        self.assertEqual(result["added"], 2)
        for note in col.notes:
            self.assertEqual([c.ord for c in note.cards()], [0])

    def test_one_way_never_touches_existing_notes_cards(self):
        col = FakeCollection()
        sync.sync_collection(col, make_payload())  # both-way: 2 cards per note
        for note in col.notes:
            self.assertEqual(len(note.cards()), 2)
        result = sync.sync_collection(col, dict(make_payload(), cards="one_way"))
        self.assertEqual(result["updated"], 2)
        for note in col.notes:
            self.assertEqual(len(note.cards()), 2)  # unchanged — nothing deleted

    def test_default_payload_without_cards_is_both_way(self):
        col = FakeCollection()
        sync.sync_collection(col, make_payload())  # no "cards" key (old server)
        for note in col.notes:
            self.assertEqual([c.ord for c in note.cards()], [0, 1])


# --- anki-addon-sync-sets (task 1): pull side — set_id on pull/pull_all,
# pull_sets(), set-scoped note_guid ---


class FakeRes(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _sets_payload(sets):
    return {"sets": sets}


SET_A = {"id": "s1", "name": "Travel", "deck": "genau.academy::German::Travel", "wordCount": 2}
SET_B = {"id": "s2", "name": "Food", "deck": "genau.academy::German::Food", "wordCount": 1}


class PullSetTests(unittest.TestCase):
    def test_pull_includes_set_param_only_when_asked(self):
        seen = []

        def opener(req, timeout=None):
            seen.append(req.full_url)
            return FakeRes(json.dumps(make_payload()).encode())

        sync.pull("https://app.example.com", "t", opener=opener)
        self.assertEqual(seen[0], "https://app.example.com/api/anki-sync/glossary")
        sync.pull("https://app.example.com", "t", opener=opener, set_id="s1")
        self.assertEqual(seen[1], "https://app.example.com/api/anki-sync/glossary?set=s1")
        # with paging params, set comes along
        sync.pull("https://app.example.com", "t", opener=opener, set_id="s1", offset=5, limit=5)
        self.assertIn("set=s1", seen[2])
        self.assertIn("offset=5", seen[2])
        self.assertIn("limit=5", seen[2])

    def test_pull_set_id_is_urlencoded(self):
        seen = []

        def opener(req, timeout=None):
            seen.append(req.full_url)
            return FakeRes(json.dumps(make_payload()).encode())

        sync.pull("https://app.example.com", "t", opener=opener, set_id="a b/c?d")
        self.assertIn("set=a%20b%2Fc%3Fd", seen[0])

    def test_pull_all_forwards_set_id_on_every_page(self):
        entries_all = [
            {"id": "w%d" % i, "word": "wort%d" % i, "translation": "t", "sentenceTarget": "",
             "sentenceTrans": "", "audioBase64": None}
            for i in range(3)
        ]
        urls = []

        def opener(req, timeout=None):
            from urllib.parse import urlparse, parse_qs
            urls.append(req.full_url)
            q = parse_qs(urlparse(req.full_url).query)
            self.assertIn("s1", q.get("set", []))
            offset = int(q.get("offset", ["0"])[0])
            limit = int(q.get("limit", ["50"])[0])
            return FakeRes(json.dumps({
                "lang": "en", "speed": 1.0, "deck": SET_A["deck"], "total": 3,
                "entries": entries_all[offset:offset + limit],
            }).encode())

        payload = sync.pull_all("https://app.example.com", "t", limit=2, opener=opener, set_id="s1")
        self.assertEqual(len(payload["entries"]), 3)
        self.assertEqual(payload["deck"], SET_A["deck"])
        self.assertEqual(len(urls), 2)
        self.assertTrue(all("set=s1" in u for u in urls))


class PullSetsTests(unittest.TestCase):
    def test_pull_sets_parses_list_and_sends_headers(self):
        seen = {}

        def opener(req, timeout=None):
            seen["url"] = req.full_url
            seen["auth"] = req.get_header("Authorization")
            seen["ver"] = req.get_header("X-ga-addon-version")
            return FakeRes(json.dumps(_sets_payload([SET_A, SET_B])).encode())

        sets = sync.pull_sets("https://app.example.com/", "ga_live_secret", opener=opener, addon_version="1.2.0")
        self.assertEqual(seen["url"], "https://app.example.com/api/anki-sync/sets")
        self.assertEqual(seen["auth"], "Bearer ga_live_secret")
        self.assertEqual(seen["ver"], "1.2.0")
        self.assertEqual([s["id"] for s in sets], ["s1", "s2"])
        self.assertEqual(sets[0]["deck"], "genau.academy::German::Travel")

    def test_pull_sets_404_means_old_server_returns_none(self):
        def opener(req, timeout=None):
            raise urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, io.BytesIO(b"{}"))

        self.assertIsNone(sync.pull_sets("https://old.example.com", "t", opener=opener))

    def test_pull_sets_401_maps_to_token_invalid(self):
        def opener(req, timeout=None):
            raise urllib.error.HTTPError(req.full_url, 401, "Unauthorized", {}, io.BytesIO(b"{}"))

        with self.assertRaises(sync.TokenInvalidError):
            sync.pull_sets("https://app.example.com", "revoked", opener=opener)

    def test_pull_sets_other_http_error_is_a_sync_error(self):
        def opener(req, timeout=None):
            raise urllib.error.HTTPError(req.full_url, 500, "boom", {}, io.BytesIO(b"x"))

        with self.assertRaises(sync.SyncError) as ctx:
            sync.pull_sets("https://app.example.com", "t", opener=opener)
        self.assertIn("HTTP 500", str(ctx.exception))


class NoteGuidSetScopeTests(unittest.TestCase):
    def test_global_guid_is_byte_identical_to_1_1_0(self):
        # The legacy formula, computed independently here: the value 1.1.0
        # produces for "der Arzt" — pinned so the global pull never changes.
        expected = "ga-" + hashlib.sha1(
            json.dumps(["ga-glossary", sync.MODEL_ID, "der Arzt"], separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        self.assertEqual(sync.note_guid("der Arzt"), expected)
        self.assertEqual(sync.note_guid("der Arzt"), sync.note_guid("der Arzt", set_id=None))

    def test_set_guid_uses_ga_set_scope_and_matches_server_formula(self):
        # Server side (src/lib/ankiExport.ts noteGuid with guidScope
        # "ga-set:<id>" on the per-set .apkg export): ga- + sha1 of
        # JSON [scope, MODEL_ID, word].
        expected = "ga-" + hashlib.sha1(
            json.dumps(["ga-set:s1", sync.MODEL_ID, "der Zug"], separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        self.assertEqual(sync.note_guid("der Zug", set_id="s1"), expected)
        # distinct from the global guid and from another set's guid; stable
        self.assertNotEqual(sync.note_guid("der Zug", set_id="s1"), sync.note_guid("der Zug"))
        self.assertNotEqual(sync.note_guid("der Zug", set_id="s1"), sync.note_guid("der Zug", set_id="s2"))
        self.assertEqual(sync.note_guid("der Zug", set_id="s1"), sync.note_guid("der Zug", set_id="s1"))


# --- anki-addon-sync-sets (task 2): sync_collection(set_id=), sync_all(),
# multi-deck result_message ---


def _entry(eid, word, translation="t", sentence="", audio=None):
    return {"id": eid, "word": word, "german": word, "translation": translation,
            "sentenceTarget": sentence, "sentenceDe": sentence,
            "sentenceTrans": "", "audioBase64": audio}


def _page(deck, entries):
    return {"lang": "en", "speed": 1.0, "deck": deck, "cards": "both",
            "total": len(entries), "entries": entries}


def _router(routes):
    """routes: list of (url-substring, handler(req)->FakeRes or raises)."""
    calls = []

    def opener(req, timeout=None):
        url = req.full_url
        calls.append(url)
        for key, handler in routes:
            if key in url:
                return handler(req)
        raise AssertionError("unexpected url %r" % url)

    return opener, calls


def _ok(body):
    return lambda req: FakeRes(json.dumps(body).encode())


def _http_error(code):
    def handler(req):
        raise urllib.error.HTTPError(req.full_url, code, "err", {}, io.BytesIO(b"{}"))
    return handler


GLOBAL_DECK = "genau.academy::German::2026-11-15"

def _has_set_param(url):
    from urllib.parse import urlparse, parse_qs
    return "set" in parse_qs(urlparse(url).query)



def _global_entries():
    return [_entry("g1", "der Arzt", "doctor"), _entry("g2", "das Brot", "bread")]


def _standard_routes(sets=None, set_handlers=None, archived=None):
    routes = [("/api/anki-sync/sets", _ok({"sets": sets if sets is not None else []}))]
    routes.append(("/api/anki-sync/glossary", _ok(_page(GLOBAL_DECK, _global_entries()))))
    # anki-archive-sync: the archived endpoint. Default is 404 (old server)
    # so existing tests keep their behavior. Tests can override with a
    # specific archived payload.
    if archived is None:
        routes.append(("/api/anki-sync/archived", _http_error(404)))
    else:
        routes.append(("/api/anki-sync/archived", _ok(archived)))
    for sid, handler in (set_handlers or {}).items():
        routes.append(("set=" + sid, handler))
    # order matters: set=... keys must be checked before the bare glossary key.
    # Keep the original sort so routes[1] is still the glossary route.
    routes.sort(key=lambda r: 0 if r[0].startswith("set=") else (1 if r[0] == "/api/anki-sync/sets" else 2))
    return routes


class MigrationProgressTests(unittest.TestCase):
    def _run_with_events(self, col):
        events = []
        original_migrate = sync.migrate_collection

        def wrapped_migrate(collection, on_progress=None):
            events.append(("migration", None))
            if on_progress is None:
                return original_migrate(collection)
            return original_migrate(collection, on_progress=on_progress)

        opener, _calls = _router(_standard_routes())
        with mock.patch.object(sync, "migrate_collection", new=wrapped_migrate):
            result = sync.sync_all(
                col,
                "https://app.example.com",
                "t",
                opener=opener,
                on_progress=lambda done, total, label: events.append(("progress", label)),
            )
        return events, result

    def test_legacy_sync_emits_migration_label_before_migration(self):
        col = FakeCollection()
        col.decks.id("Language Skill Up::German")
        events, _result = self._run_with_events(col)
        migration_index = events.index(("migration", None))
        self.assertEqual(events[0], ("progress", sync.PHASE_MIGRATION))
        self.assertEqual(events[migration_index - 1], ("progress", sync.PHASE_MIGRATION))

    def test_clean_sync_does_not_emit_migration_label(self):
        events, _result = self._run_with_events(FakeCollection())
        labels = [label for kind, label in events if kind == "progress"]
        self.assertNotIn(sync.PHASE_MIGRATION, labels)

    def test_migration_label_precedes_notes_label(self):
        col = FakeCollection()
        col.decks.id("Language Skill Up::German")
        events, _result = self._run_with_events(col)
        labels = [label for kind, label in events if kind == "progress"]
        self.assertLess(labels.index(sync.PHASE_MIGRATION), labels.index(sync.PHASE_NOTES))

    def test_clean_sync_with_object_results_matches_tuple_flow(self):
        tuple_col = FakeCollection()
        object_col = FakeCollection()
        object_col.decks.object_results = True

        tuple_events, tuple_result = self._run_with_events(tuple_col)
        object_events, object_result = self._run_with_events(object_col)

        self.assertEqual(object_result, tuple_result)
        self.assertEqual(object_events, tuple_events)
        labels = [label for kind, label in object_events if kind == "progress"]
        self.assertNotIn(sync.PHASE_MIGRATION, labels)

    def test_legacy_sync_with_object_results_emits_migration_label(self):
        col = FakeCollection()
        col.decks.object_results = True
        col.decks.id("Language Skill Up::German")

        events, result = self._run_with_events(col)

        migration_index = events.index(("migration", None))
        self.assertEqual(events[0], ("progress", sync.PHASE_MIGRATION))
        self.assertEqual(events[migration_index - 1], ("progress", sync.PHASE_MIGRATION))
        self.assertEqual(result["failures"], [])
        self.assertEqual(len(result["decks"]), 1)

    def test_blocked_deck_is_reported_in_sync_result(self):
        col = FakeCollection()
        old_parent = "Language Skill Up::German"
        old_child = old_parent + "::Filtered"
        col.decks.id(old_parent)
        child_id = col.decks.id(old_child)
        col.decks.types[child_id] = 1

        _events, result = self._run_with_events(col)

        self.assertTrue(any(
            failure["deck"] == old_parent and "filtered descendant" in failure["error"]
            for failure in result["failures"]
        ))

    def test_migrate_collection_reports_four_phases(self):
        col = FakeCollection()
        col.decks.id("Language Skill Up::German")
        events = []
        sync.migrate_collection(
            col, on_progress=lambda done, total: events.append((done, total)),
        )
        self.assertEqual(events, [(1, 4), (2, 4), (3, 4), (4, 4)])

    def test_legacy_sync_emits_fixed_migration_counter(self):
        col = FakeCollection()
        col.decks.id("Language Skill Up::German")
        events = []
        opener, _ = _router(_standard_routes())
        sync.sync_all(
            col, "https://app.example.com", "t", opener=opener,
            on_progress=lambda done, total, label: events.append((done, total))
            if label == sync.PHASE_MIGRATION else None,
        )
        self.assertEqual(events, [(0, 4), (1, 4), (2, 4), (3, 4), (4, 4)])

    def test_migration_error_does_not_emit_final_phase(self):
        col = FakeCollection()
        col.decks.id("Language Skill Up::German")
        events = []
        opener, _ = _router(_standard_routes())
        with mock.patch.object(sync, "migrate_media", side_effect=RuntimeError("media failed")):
            with self.assertRaises(RuntimeError):
                sync.sync_all(
                    col, "https://app.example.com", "t", opener=opener,
                    on_progress=lambda done, total, label: events.append((done, total))
                    if label == sync.PHASE_MIGRATION else None,
                )
        self.assertEqual(events, [(0, 4), (1, 4), (2, 4), (3, 4)])
        self.assertNotIn((4, 4), events)


class DeckMigrationTests(unittest.TestCase):
    def _model(self, col):
        model = col.models.new("genau.academy")
        for name in sync.FIELD_NAMES:
            col.models.add_field(model, col.models.new_field(name))
        template = col.models.new_template("card")
        template["qfmt"] = "front"
        template["afmt"] = "back"
        col.models.add_template(model, template)
        col.models.add_dict(model)
        return model

    def _add_note(self, col, model, deck_id, tag, word):
        note = col.new_note(model)
        note.tags = [tag]
        note.guid = sync.note_guid(word)
        note["Word"] = word
        note["Translation"] = "translation"
        col.add_note(note, deck_id)
        return note

    def test_rename_uses_deck_id_and_preserves_cards(self):
        col = FakeCollection()
        model = self._model(col)
        old_name = "Language Skill Up::German"
        new_name = "genau.academy::German"
        old_id = col.decks.id(old_name)
        note = self._add_note(col, model, old_id, "ga_w1", "der Arzt")
        card_ids = [card.id for card in note.cards()]

        sync.migrate_decks(col)

        self.assertEqual(col.decks.rename_calls, [(old_id, new_name)])
        self.assertNotIn(old_name, col.decks.names)
        self.assertIn(new_name, col.decks.names)
        self.assertEqual([card.did for card in note.cards()], [old_id])
        self.assertEqual([card.id for card in note.cards()], card_ids)
        self.assertEqual(len(col.notes), 1)

    def test_existing_target_merges_cards_without_duplicate(self):
        col = FakeCollection()
        model = self._model(col)
        old_name = "Language Skill Up::German"
        new_name = "genau.academy::German"
        old_id = col.decks.id(old_name)
        target_id = col.decks.id(new_name)
        old_note = self._add_note(col, model, old_id, "ga_old", "der Alte")
        target_note = self._add_note(col, model, target_id, "ga_target", "der Ziel")

        sync.migrate_decks(col)

        self.assertNotIn(old_name, col.decks.names)
        self.assertIn(new_name, col.decks.names)
        self.assertEqual(len(col.notes), 2)
        self.assertEqual({card.did for card in old_note.cards()}, {target_id})
        self.assertEqual({card.did for card in target_note.cards()}, {target_id})
        self.assertEqual(len({card.id for note in col.notes for card in note.cards()}), 2)
        self.assertIn([old_id], col.decks.remove_calls)

    def test_nested_decks_are_migrated_without_orphaning(self):
        col = FakeCollection()
        model = self._model(col)
        old_parent = "Language Skill Up::German"
        old_child = old_parent + "::Legacy"
        parent_id = col.decks.id(old_parent)
        child_id = col.decks.id(old_child)
        parent_note = self._add_note(col, model, parent_id, "ga_parent", "der Parent")
        child_note = self._add_note(col, model, child_id, "ga_child", "der Child")

        sync.migrate_decks(col)

        self.assertNotIn(old_parent, col.decks.names)
        self.assertNotIn(old_child, col.decks.names)
        self.assertIn("genau.academy::German", col.decks.names)
        self.assertIn("genau.academy::German::Legacy", col.decks.names)
        self.assertEqual(len(col.notes), 2)
        self.assertEqual({card.did for card in parent_note.cards()}, {parent_id})
        self.assertEqual({card.did for card in child_note.cards()}, {child_id})

    def test_unrelated_deck_is_untouched(self):
        col = FakeCollection()
        model = self._model(col)
        old_id = col.decks.id("Language Skill Up::German")
        unrelated_id = col.decks.id("Other::Deck")
        self._add_note(col, model, old_id, "ga_old", "der Alte")
        unrelated_note = self._add_note(col, model, unrelated_id, "ga_other", "der Andere")

        sync.migrate_decks(col)

        self.assertIn("Other::Deck", col.decks.names)
        self.assertEqual({card.did for card in unrelated_note.cards()}, {unrelated_id})
        self.assertEqual(col.decks.rename_calls, [(old_id, "genau.academy::German")])

    def test_nested_target_collision_merges_deepest_first(self):
        col = FakeCollection()
        model = self._model(col)
        old_parent = "Language Skill Up::German"
        old_child = old_parent + "::Legacy"
        new_parent = "genau.academy::German"
        new_child = new_parent + "::Legacy"
        old_parent_id = col.decks.id(old_parent)
        old_child_id = col.decks.id(old_child)
        target_parent_id = col.decks.id(new_parent)
        target_child_id = col.decks.id(new_child)
        old_parent_note = self._add_note(col, model, old_parent_id, "ga_op", "der OP")
        old_child_note = self._add_note(col, model, old_child_id, "ga_oc", "der OC")
        self._add_note(col, model, target_parent_id, "ga_tp", "der TP")
        self._add_note(col, model, target_child_id, "ga_tc", "der TC")

        sync.migrate_decks(col)

        self.assertNotIn(old_parent, col.decks.names)
        self.assertNotIn(old_child, col.decks.names)
        self.assertEqual({card.did for card in old_parent_note.cards()}, {target_parent_id})
        self.assertEqual({card.did for card in old_child_note.cards()}, {target_child_id})
        self.assertEqual(len(col.notes), 4)
        self.assertEqual(col.decks.remove_calls, [[old_child_id], [old_parent_id]])

    def test_parent_rename_preserves_filtered_child(self):
        col = FakeCollection()
        model = self._model(col)
        old_parent = "Language Skill Up::German"
        old_child = old_parent + "::Filtered"
        old_normal_child = old_parent + "::Normal"
        parent_id = col.decks.id(old_parent)
        child_id = col.decks.id(old_child)
        normal_child_id = col.decks.id(old_normal_child)
        col.decks.types[child_id] = 1
        self._add_note(col, model, parent_id, "ga_parent", "der Parent")
        self._add_note(col, model, child_id, "ga_child", "der Child")
        self._add_note(col, model, normal_child_id, "ga_normal", "der Normal")

        unsupported = sync.migrate_decks(col)

        self.assertIn(old_parent, col.decks.names)
        self.assertIn(old_child, col.decks.names)
        self.assertIn(old_normal_child, col.decks.names)
        self.assertEqual(len(unsupported), 1)
        self.assertEqual(unsupported[0]["deck"], old_parent)
        self.assertIn("filtered descendant", unsupported[0]["error"])
        self.assertEqual(col.decks.rename_calls, [])
        self.assertEqual(col.decks.remove_calls, [])

    def test_child_deck_guard_with_object_results(self):
        col = FakeCollection()
        col.decks.object_results = True
        old_name = "Language Skill Up::German"
        old_child = old_name + "::Legacy"
        old_id = col.decks.id(old_name)
        col.decks.id(old_child)
        target_id = col.decks.id("genau.academy::German")

        with self.assertRaises(sync.SyncError) as ctx:
            sync._merge_deck_into_target(col, old_name, old_id, target_id)

        self.assertIn("still has child decks", str(ctx.exception))
        self.assertEqual(col.decks.remove_calls, [])
        self.assertIn(old_name, col.decks.names)
        self.assertIn(old_child, col.decks.names)

    def test_filtered_descendant_protection_with_object_results(self):
        col = FakeCollection()
        col.decks.object_results = True
        old_parent = "Language Skill Up::German"
        old_child = old_parent + "::Filtered"
        old_normal_child = old_parent + "::Normal"
        col.decks.id(old_parent)
        child_id = col.decks.id(old_child)
        col.decks.id(old_normal_child)
        col.decks.types[child_id] = 1

        unsupported = sync.migrate_decks(col)

        self.assertEqual(len(unsupported), 1)
        self.assertEqual(unsupported[0]["deck"], old_parent)
        self.assertIn("filtered descendant", unsupported[0]["error"])
        self.assertEqual(col.decks.rename_calls, [])
        self.assertEqual(col.decks.remove_calls, [])
        self.assertIn(old_parent, col.decks.names)
        self.assertIn(old_child, col.decks.names)
        self.assertIn(old_normal_child, col.decks.names)

    def test_filtered_deck_is_left_untouched_and_reported(self):
        col = FakeCollection()
        model = self._model(col)
        old_name = "Language Skill Up::Filtered"
        old_id = col.decks.id(old_name)
        col.decks.types[old_id] = 1
        note = self._add_note(col, model, old_id, "ga_filtered", "der Filter")

        unsupported = sync.migrate_decks(col)

        self.assertEqual(unsupported, [{"deck": old_name, "error": "Filtered deck migration is not supported"}])
        self.assertIn(old_name, col.decks.names)
        self.assertEqual({card.did for card in note.cards()}, {old_id})
        self.assertEqual(col.decks.rename_calls, [])
        self.assertEqual(col.decks.remove_calls, [])


class DeckFallbackTests(unittest.TestCase):
    def _model(self, col):
        model = col.models.new("genau.academy")
        for name in sync.FIELD_NAMES:
            col.models.add_field(model, col.models.new_field(name))
        template = col.models.new_template("card")
        template["qfmt"] = "front"
        template["afmt"] = "back"
        col.models.add_template(model, template)
        col.models.add_dict(model)
        return model

    def _add_note(self, col, model, deck_id, tag, word):
        note = col.new_note(model)
        note.tags = [tag]
        note.guid = sync.note_guid(word)
        note["Word"] = word
        note["Translation"] = "translation"
        col.add_note(note, deck_id)
        return note

    def test_rename_failure_without_target_does_not_remove_deck(self):
        col = FakeCollection()
        model = self._model(col)
        old_parent = "Language Skill Up::German"
        old_child = old_parent + "::Legacy"
        parent_id = col.decks.id(old_parent)
        child_id = col.decks.id(old_child)
        unrelated_id = col.decks.id("Other::Deck")
        self._add_note(col, model, parent_id, "ga_parent", "der Parent")
        self._add_note(col, model, child_id, "ga_child", "der Child")
        self._add_note(col, model, unrelated_id, "ga_other", "der Andere")

        with mock.patch.object(col.decks, "rename", side_effect=RuntimeError("rename failed")):
            with self.assertRaises(RuntimeError):
                sync.migrate_decks(col)

        self.assertIn(old_parent, col.decks.names)
        self.assertIn(old_child, col.decks.names)
        self.assertIn("Other::Deck", col.decks.names)
        self.assertEqual(len(col.notes), 3)
        self.assertEqual(col.decks.remove_calls, [])

    def test_merge_api_error_does_not_remove_deck(self):
        col = FakeCollection()
        model = self._model(col)
        old_name = "Language Skill Up::German"
        target_name = "genau.academy::German"
        old_id = col.decks.id(old_name)
        col.decks.id(target_name)
        self._add_note(col, model, old_id, "ga_old", "der Alte")

        with mock.patch.object(col, "set_deck", side_effect=TypeError("bad API signature")):
            with self.assertRaises(TypeError):
                sync.migrate_decks(col)

        self.assertIn(old_name, col.decks.names)
        self.assertEqual(col.decks.remove_calls, [])

    def test_fallback_preserves_target_and_unrelated_decks(self):
        col = FakeCollection()
        model = self._model(col)
        old_name = "Language Skill Up::German"
        target_name = "genau.academy::German"
        old_id = col.decks.id(old_name)
        target_id = col.decks.id(target_name)
        unrelated_id = col.decks.id("Other::Deck")
        self._add_note(col, model, old_id, "ga_old", "der Alte")
        target_note = self._add_note(col, model, target_id, "ga_target", "der Ziel")
        unrelated_note = self._add_note(col, model, unrelated_id, "ga_other", "der Andere")

        with mock.patch.object(col, "set_deck", side_effect=RuntimeError("merge failed")):
            sync.migrate_decks(col)

        self.assertNotIn(old_name, col.decks.names)
        self.assertIn(target_name, col.decks.names)
        self.assertIn("Other::Deck", col.decks.names)
        self.assertEqual({note.id for note in col.notes}, {target_note.id, unrelated_note.id})
        self.assertEqual(col.decks.remove_calls, [[old_id]])

    def test_fallback_preserves_filtered_descendant(self):
        col = FakeCollection()
        model = self._model(col)
        old_parent = "Language Skill Up::German"
        old_child = old_parent + "::Filtered"
        target_name = "genau.academy::German"
        parent_id = col.decks.id(old_parent)
        child_id = col.decks.id(old_child)
        col.decks.types[child_id] = 1
        col.decks.id(target_name)
        self._add_note(col, model, parent_id, "ga_parent", "der Parent")
        self._add_note(col, model, child_id, "ga_child", "der Child")

        with mock.patch.object(col, "set_deck", side_effect=RuntimeError("merge failed")) as set_deck:
            unsupported = sync.migrate_decks(col)

        set_deck.assert_not_called()
        self.assertEqual(len(unsupported), 1)
        self.assertEqual(unsupported[0]["deck"], old_parent)
        self.assertIn("filtered descendant", unsupported[0]["error"])
        self.assertIn(old_parent, col.decks.names)
        self.assertIn(old_child, col.decks.names)
        self.assertIn(target_name, col.decks.names)
        self.assertEqual(col.decks.remove_calls, [])

    def test_fallback_preserves_filtered_descendant_with_object_results(self):
        col = FakeCollection()
        col.decks.object_results = True
        old_parent = "Language Skill Up::German"
        old_child = old_parent + "::Filtered"
        parent_id = col.decks.id(old_parent)
        child_id = col.decks.id(old_child)
        col.decks.types[child_id] = 1

        removed = sync._fallback_failed_decks(col, [(old_parent, parent_id)])

        self.assertFalse(removed)
        self.assertIn(old_parent, col.decks.names)
        self.assertIn(old_child, col.decks.names)
        self.assertEqual(col.decks.remove_calls, [])

    def test_unrelated_migration_error_does_not_remove_deck(self):
        col = FakeCollection()
        self._model(col)
        old_name = "Language Skill Up::German"
        col.decks.id(old_name)

        with mock.patch.object(sync, "migrate_notetype", side_effect=RuntimeError("notetype failed")):
            with self.assertRaises(RuntimeError):
                sync.migrate_collection(col)

        self.assertIn(old_name, col.decks.names)
        self.assertEqual(col.decks.remove_calls, [])

    def test_stale_old_id_with_object_results_does_not_remove_deck(self):
        col = FakeCollection()
        col.decks.object_results = True
        model = self._model(col)
        old_name = "Language Skill Up::German"
        old_id = col.decks.id(old_name)
        self._add_note(col, model, old_id, "ga_old", "der Alte")
        before = [
            (note.id, list(note.tags), list(note.fields),
             [card.did for card in note.cards()])
            for note in col.notes
        ]
        col.decks.names["Renamed::Deck"] = col.decks.names.pop(old_name)

        removed = sync._fallback_failed_decks(col, [(old_name, old_id)])

        self.assertFalse(removed)
        self.assertIn("Renamed::Deck", col.decks.names)
        self.assertEqual(col.decks.remove_calls, [])
        self.assertEqual(
            [
                (note.id, list(note.tags), list(note.fields),
                 [card.did for card in note.cards()])
                for note in col.notes
            ],
            before,
        )

    def test_stale_old_id_does_not_remove_deck(self):
        col = FakeCollection()
        self._model(col)
        old_name = "Language Skill Up::German"
        old_id = col.decks.id(old_name)

        def stale_rename(deck_or_id, new_name):
            deck_id = col.decks._resolve_id(deck_or_id)
            current_name = next(name for name, did in col.decks.names.items() if did == deck_id)
            col.decks.names["Renamed::Deck"] = col.decks.names.pop(current_name)
            raise RuntimeError("stale rename")

        with mock.patch.object(col.decks, "rename", side_effect=stale_rename):
            with self.assertRaises(RuntimeError):
                sync.migrate_decks(col)

        self.assertIn("Renamed::Deck", col.decks.names)
        self.assertEqual(col.decks.remove_calls, [])


class SyncAllTests(unittest.TestCase):
    def test_happy_path_global_plus_sets_into_their_decks(self):
        set_a_entries = [_entry("wa1", "der Zug", "train"), _entry("wa2", "der Arzt", "doctor")]
        set_b_entries = [_entry("wb1", "das Brot", "bread")]
        routes = _standard_routes(
            sets=[SET_A, SET_B],
            set_handlers={
                "s1": _ok(_page(SET_A["deck"], set_a_entries)),
                "s2": _ok(_page(SET_B["deck"], set_b_entries)),
            },
        )
        opener, calls = _router(routes)
        col = FakeCollection()
        result = sync.sync_all(col, "https://app.example.com", "t", opener=opener)
        self.assertEqual(result["failures"], [])
        self.assertEqual([d["deck"] for d in result["decks"]], [GLOBAL_DECK, SET_A["deck"], SET_B["deck"]])
        self.assertEqual([d["total"] for d in result["decks"]], [2, 2, 1])
        # every set pulled with ?set=, the global pull without a set param
        self.assertTrue(any("/api/anki-sync/glossary" in u and not _has_set_param(u) for u in calls))
        self.assertTrue(any(_has_set_param(u) and "s1" in u for u in calls))
        self.assertTrue(any(_has_set_param(u) and "s2" in u for u in calls))
        # 5 notes; "der Arzt" exists twice (global + set A) with distinct guids
        self.assertEqual(len(col.notes), 5)
        arzt = [n for n in col.notes if n.fields[0] == "der Arzt"]
        self.assertEqual(len(arzt), 2)
        self.assertNotEqual(arzt[0].guid, arzt[1].guid)
        self.assertIn(sync.note_guid("der Arzt"), {arzt[0].guid, arzt[1].guid})
        self.assertIn(sync.note_guid("der Arzt", set_id="s1"), {arzt[0].guid, arzt[1].guid})
        # notes landed in their payload decks
        deck_ids = {name: did for name, did in col.decks.names.items()}
        for n in col.notes:
            self.assertIn(n.deck_id, deck_ids.values())
        set_a_note = next(n for n in col.notes if "ga_wa1" in n.tags)
        self.assertEqual(set_a_note.deck_id, deck_ids[SET_A["deck"]])
        # re-sync updates in place, adds nothing new
        result2 = sync.sync_all(col, "https://app.example.com", "t", opener=opener)
        self.assertEqual(len(col.notes), 5)
        self.assertEqual(sum(d["updated"] for d in result2["decks"]), 5)
        self.assertEqual(sum(d["added"] for d in result2["decks"]), 0)

    def test_old_server_404_on_sets_means_global_only_and_1_1_0_message(self):
        routes = _standard_routes(sets=None)
        routes[0] = ("/api/anki-sync/sets", _http_error(404))
        opener, calls = _router(routes)
        col = FakeCollection()
        result = sync.sync_all(col, "https://old.example.com", "t", opener=opener)
        self.assertEqual(result["failures"], [])
        self.assertEqual(len(result["decks"]), 1)
        self.assertEqual(result["decks"][0]["deck"], GLOBAL_DECK)
        self.assertFalse(any(_has_set_param(u) for u in calls))
        # anki-sync-result-ui: short deck name, concise single-deck message
        msg = sync.result_message(result)
        self.assertIn("Sync complete", msg)
        self.assertIn("2026-11-15", msg)
        self.assertNotIn("genau.academy::German::", msg)
        self.assertIn("2 words", msg)
        self.assertIn("2 new", msg)

    def test_failing_set_is_retried_once_then_reported_others_continue(self):
        routes = _standard_routes(
            sets=[SET_A, SET_B],
            set_handlers={
                "s1": _ok(_page(SET_A["deck"], [_entry("wa1", "der Zug")])),
                "s2": _http_error(500),
            },
        )
        opener, calls = _router(routes)
        col = FakeCollection()
        result = sync.sync_all(col, "https://app.example.com", "t", opener=opener)
        self.assertEqual([d["deck"] for d in result["decks"]], [GLOBAL_DECK, SET_A["deck"]])
        self.assertEqual(len(result["failures"]), 1)
        self.assertEqual(result["failures"][0]["deck"], SET_B["deck"])
        self.assertIn("HTTP 500", result["failures"][0]["error"])
        # exactly one retry: two attempts for set=s2
        self.assertEqual(len([u for u in calls if _has_set_param(u) and "s2" in u]), 2)
        msg = sync.result_message(result)
        # anki-sync-result-ui: failure shows the short deck name with the error
        self.assertIn("Food", msg)
        self.assertIn("HTTP 500", msg)
        self.assertNotIn("genau.academy::German::Food", msg)
        self.assertIn(sync.RESTART_NOTE, msg)

    def test_401_on_sets_list_raises_token_invalid(self):
        routes = _standard_routes()
        routes[0] = ("/api/anki-sync/sets", _http_error(401))
        opener, _ = _router(routes)
        with self.assertRaises(sync.TokenInvalidError):
            sync.sync_all(FakeCollection(), "https://app.example.com", "revoked", opener=opener)

    def test_sets_list_error_retried_once_then_reported_global_still_synced(self):
        routes = _standard_routes()
        routes[0] = ("/api/anki-sync/sets", _http_error(500))
        opener, calls = _router(routes)
        col = FakeCollection()
        result = sync.sync_all(col, "https://app.example.com", "t", opener=opener)
        self.assertEqual(len(result["decks"]), 1)
        self.assertEqual(len(result["failures"]), 1)
        self.assertEqual(result["failures"][0]["deck"], "Set list")
        self.assertEqual(len([u for u in calls if "/api/anki-sync/sets" in u]), 2)
        self.assertEqual(len(col.notes), 2)

    def test_empty_set_creates_no_deck(self):
        routes = _standard_routes(
            sets=[SET_A],
            set_handlers={"s1": _ok(_page(SET_A["deck"], []))},
        )
        opener, _ = _router(routes)
        col = FakeCollection()
        result = sync.sync_all(col, "https://app.example.com", "t", opener=opener)
        self.assertEqual(result["decks"][1]["total"], 0)
        self.assertNotIn(SET_A["deck"], col.decks.names)

    def test_empty_everything_keeps_nothing_to_sync_message(self):
        routes = _standard_routes(sets=[])
        routes[1] = ("/api/anki-sync/glossary", _ok(_page(GLOBAL_DECK, [])))
        opener, _ = _router(routes)
        result = sync.sync_all(FakeCollection(), "https://app.example.com", "t", opener=opener)
        self.assertIn("Nothing to sync", sync.result_message(result))

    def test_progress_callback_gets_phase_labels(self):
        routes = _standard_routes(sets=[SET_A], set_handlers={"s1": _ok(_page(SET_A["deck"], [_entry("wa1", "der Zug")]))})
        opener, _ = _router(routes)
        seen = []
        sync.sync_all(FakeCollection(), "https://app.example.com", "t", opener=opener,
                      on_progress=lambda d, t, label: seen.append(label))
        # notes-first-audio: the bar names the two phases; the download line still
        # carries the short deck name (no "genau.academy::" prefix).
        self.assertTrue(any(l == sync.PHASE_NOTES for l in seen))
        self.assertTrue(any("Downloading" in l and "glossary" in l for l in seen))
        self.assertTrue(any("Downloading" in l and "Travel" in l for l in seen))
        self.assertFalse(any("genau.academy::" in l for l in seen))



# --- notes-first-audio (add-on task 4): two phases in sync_all ---


def _audio_call(req):
    return json.loads(req.data.decode("utf-8"))


def _audio_ok(skip=(), payload=b"\x01\x02"):
    """A working /api/anki-sync/audio: audio for every id except `skip`."""
    def handler(req):
        ids = _audio_call(req)["ids"]
        entries = []
        for eid in ids:
            if eid in skip:
                entries.append({"id": eid, "audioBase64": None})
            else:
                entries.append({"id": eid, "audioBase64": base64.b64encode(payload).decode()})
        return FakeRes(json.dumps({"entries": entries}).encode())
    return handler


def _audio_recording(sink, handler=None):
    handler = handler or _audio_ok()
    def wrapped(req):
        sink.append(_audio_call(req))
        return handler(req)
    return wrapped


def _sentences_page(deck, ids_words):
    return _page(deck, [_entry(eid, word, sentence="Satz %s." % word) for eid, word in ids_words])


class NotesFirstSyncAllTests(unittest.TestCase):
    """sync_all writes every note first (text-only pulls) and only then fetches
    audio for the notes that still need it — so an interruption keeps the notes
    and a re-sync costs no TTS."""

    def _routes(self, *, sets=None, set_handlers=None, audio=None, glossary=None):
        routes = _standard_routes(sets=sets, set_handlers=set_handlers)
        routes.append(("/api/anki-sync/audio", audio or _audio_ok()))
        routes = [(k, v) for k, v in routes if not (k == "/api/anki-sync/glossary" and glossary is not None)]
        if glossary is not None:
            routes.append(("/api/anki-sync/glossary", glossary))
        routes.sort(key=lambda r: 0 if r[0].startswith("set=") else (1 if r[0] == "/api/anki-sync/sets" else (2 if r[0] == "/api/anki-sync/glossary" else 3)))
        return routes

    def test_every_note_is_written_before_the_first_audio_request(self):
        col = FakeCollection()
        notes_at_audio = []
        audio = _audio_recording([], handler=_audio_ok())
        def audio_handler(req):
            notes_at_audio.append(len(col.notes))
            return audio(req)
        routes = self._routes(
            sets=[SET_A],
            set_handlers={"s1": _ok(_sentences_page(SET_A["deck"], [("wa1", "der Zug")]))},
            audio=audio_handler,
            glossary=_ok(_sentences_page(GLOBAL_DECK, [("g1", "der Arzt"), ("g2", "das Brot")])),
        )
        opener, calls = _router(routes)
        result = sync.sync_all(col, "https://app.example.com", "t", opener=opener)
        self.assertEqual(result["failures"], [])
        self.assertEqual(len(col.notes), 3)
        # every audio request came after all three notes existed
        self.assertEqual(notes_at_audio, [3, 3])  # one per deck
        for note in col.notes:
            self.assertTrue(note.fields[4].startswith("[sound:ga_"))
        # every pull asked for text only, at the 200-entry page size
        for url in calls:
            if "/api/anki-sync/glossary" in url:
                self.assertIn("audio=0", url)
                self.assertIn("limit=200", url)

    def test_second_run_requests_no_audio_and_creates_no_duplicates(self):
        calls = []
        routes = self._routes(
            sets=[],
            audio=_audio_recording(calls),
            glossary=_ok(_sentences_page(GLOBAL_DECK, [("g1", "der Arzt")])),
        )
        opener, _ = _router(routes)
        col = FakeCollection()
        sync.sync_all(col, "https://app.example.com", "t", opener=opener)
        self.assertEqual(len(calls), 1)
        calls.clear()
        result = sync.sync_all(col, "https://app.example.com", "t", opener=opener)
        self.assertEqual(calls, [])  # AC4: zero audio work on an unchanged re-sync
        self.assertEqual(len(col.notes), 1)
        self.assertEqual(result["decks"][0]["updated"], 1)
        self.assertEqual(result["decks"][0]["added"], 0)

    def test_a_broken_audio_phase_leaves_the_notes_and_the_next_run_resumes(self):
        routes = self._routes(
            sets=[],
            audio=_http_error(500),
            glossary=_ok(_sentences_page(GLOBAL_DECK, [("g1", "der Arzt"), ("g2", "das Brot")])),
        )
        opener, _ = _router(routes)
        col = FakeCollection()
        result = sync.sync_all(col, "https://app.example.com", "t", opener=opener)
        # the notes landed, the audio is reported as failed, nothing is lost
        self.assertEqual(len(col.notes), 2)
        self.assertEqual(result["decks"][0]["added"], 2)
        self.assertEqual(result["decks"][0]["skipped_audio"], 2)
        self.assertTrue(result["failures"])
        # the next run fetches audio for exactly the two still-missing ids
        calls = []
        routes = self._routes(sets=[], audio=_audio_recording(calls),
                              glossary=_ok(_sentences_page(GLOBAL_DECK, [("g1", "der Arzt"), ("g2", "das Brot")])))
        opener2, _ = _router(routes)
        sync.sync_all(col, "https://app.example.com", "t", opener=opener2)
        self.assertEqual(len(calls), 1)
        self.assertEqual(sorted(calls[0]["ids"]), ["g1", "g2"])
        self.assertEqual(len(col.notes), 2)  # no duplicates
        for note in col.notes:
            self.assertTrue(note.fields[4].startswith("[sound:"))

    def test_old_server_ignoring_audio_param_still_writes_audio_inline(self):
        b64 = base64.b64encode(b"\x09").decode()
        page = _page(GLOBAL_DECK, [_entry("g1", "der Arzt", sentence="Satz.", audio=b64)])
        routes = self._routes(sets=[], audio=_audio_ok(), glossary=_ok(page))
        opener, calls = _router(routes)
        col = FakeCollection()
        result = sync.sync_all(col, "https://app.example.com", "t", opener=opener)
        self.assertEqual(result["decks"][0]["added"], 1)
        self.assertEqual(col.notes[0].fields[4], "[sound:ga_g1.mp3]")
        self.assertEqual(col.media.files["ga_g1.mp3"], b"\x09")
        # the fallback is a single-phase sync: no audio request at all
        self.assertFalse(any("/api/anki-sync/audio" in u for u in calls))

    def test_speed_without_regenerate_only_fetches_audio_for_new_notes(self):
        calls = []
        routes = self._routes(sets=[], audio=_audio_recording(calls),
                              glossary=_ok(_sentences_page(GLOBAL_DECK, [("g1", "der Arzt")])))
        opener, _ = _router(routes)
        col = FakeCollection()
        sync.sync_all(col, "https://app.example.com", "t", opener=opener)
        calls.clear()
        # re-sync at a different speed without "regenerate all audio"
        sync.sync_all(col, "https://app.example.com", "t", opener=opener, speed=0.8)
        self.assertEqual(calls, [])
        # a new word arrives → only its audio is fetched, at the new speed
        routes = self._routes(sets=[], audio=_audio_recording(calls),
                              glossary=_ok(_sentences_page(GLOBAL_DECK, [("g1", "der Arzt"), ("g3", "die Katze")])))
        opener2, _ = _router(routes)
        sync.sync_all(col, "https://app.example.com", "t", opener=opener2, speed=0.8)
        self.assertEqual(calls, [{"ids": ["g3"], "speed": 0.8}])
        self.assertEqual(col.media.files["ga_g3.mp3"], b"\x01\x02")
        self.assertEqual(col.media.files["ga_g1.mp3"], b"\x01\x02")  # untouched

    def test_regenerate_requests_every_entry_with_a_sentence_and_forces_the_cache(self):
        calls = []
        routes = self._routes(sets=[], audio=_audio_recording(calls),
                              glossary=_ok(_sentences_page(GLOBAL_DECK, [("g1", "der Arzt"), ("g2", "das Brot")])))
        opener, _ = _router(routes)
        col = FakeCollection()
        sync.sync_all(col, "https://app.example.com", "t", opener=opener)
        calls.clear()
        sync.sync_all(col, "https://app.example.com", "t", opener=opener,
                      regenerate_audio=True, force=True)
        self.assertEqual(len(calls), 1)
        self.assertEqual(sorted(calls[0]["ids"]), ["g1", "g2"])
        self.assertTrue(calls[0]["force"])

    def test_audio_endpoint_absent_keeps_notes_and_counts_the_audio_skipped(self):
        routes = self._routes(sets=[], audio=_http_error(404),
                              glossary=_ok(_sentences_page(GLOBAL_DECK, [("g1", "der Arzt")])))
        opener, _ = _router(routes)
        col = FakeCollection()
        result = sync.sync_all(col, "https://app.example.com", "t", opener=opener)
        self.assertEqual(len(col.notes), 1)
        self.assertEqual(result["decks"][0]["skipped_audio"], 1)
        self.assertEqual(col.notes[0].fields[4], "")

    def test_audio_batches_are_chunked_at_the_server_cap(self):
        ids = [("g%d" % i, "wort%d" % i) for i in range(sync.AUDIO_BATCH + 5)]
        # one glossary page big enough to need two audio requests
        calls = []
        routes = self._routes(sets=[], audio=_audio_recording(calls), glossary=_ok(_sentences_page(GLOBAL_DECK, ids)))
        opener, _ = _router(routes)
        col = FakeCollection()
        sync.sync_all(col, "https://app.example.com", "t", opener=opener)
        self.assertEqual([len(c["ids"]) for c in calls], [sync.AUDIO_BATCH, 5])
        self.assertEqual(len(col.notes), len(ids))

    def test_sets_request_their_audio_with_the_set_scope(self):
        calls = []
        routes = self._routes(
            sets=[SET_A],
            set_handlers={"s1": _ok(_sentences_page(SET_A["deck"], [("wa1", "der Zug")]))},
            audio=_audio_recording(calls),
            glossary=_ok(_sentences_page(GLOBAL_DECK, [("g1", "der Arzt")])),
        )
        opener, _ = _router(routes)
        col = FakeCollection()
        sync.sync_all(col, "https://app.example.com", "t", opener=opener)
        self.assertEqual(calls, [{"ids": ["g1"]}, {"ids": ["wa1"], "set": "s1"}])
        self.assertEqual(len(col.notes), 2)

    def test_audio_progress_precedes_request_and_ends_at_total(self):
        events = []
        audio_handler = _audio_ok()

        def recording_audio(req):
            events.append(("request", None, None))
            return audio_handler(req)

        routes = self._routes(
            sets=[],
            audio=recording_audio,
            glossary=_ok(_sentences_page(GLOBAL_DECK, [("g1", "der Arzt"), ("g2", "das Brot")])),
        )
        opener, _ = _router(routes)

        def on_progress(done, total, label):
            if label == sync.PHASE_AUDIO:
                events.append(("progress", done, total))

        result = sync.sync_all(
            FakeCollection(), "https://app.example.com", "t", opener=opener,
            on_progress=on_progress,
        )
        self.assertEqual(result["failures"], [])
        first_request = next(i for i, event in enumerate(events) if event[0] == "request")
        first_progress = next(i for i, event in enumerate(events) if event[0] == "progress")
        self.assertLess(first_progress, first_request)
        progress_values = [(event[1], event[2]) for event in events if event[0] == "progress"]
        self.assertEqual(progress_values, sorted(progress_values))
        self.assertEqual(progress_values[-1], (2, 2))

    def test_audio_progress_precedes_retry_attempts(self):
        events = []
        audio_calls = []

        def flaky_audio(req):
            audio_calls.append(req)
            events.append(("request", len(audio_calls), None))
            if len(audio_calls) == 1:
                raise urllib.error.HTTPError(
                    req.full_url, 500, "err", {}, io.BytesIO(b"{}"),
                )
            return _audio_ok()(req)

        routes = self._routes(
            sets=[],
            audio=flaky_audio,
            glossary=_ok(_sentences_page(GLOBAL_DECK, [("g1", "der Arzt")])),
        )
        opener, _ = _router(routes)

        def on_progress(done, total, label):
            if label == sync.PHASE_AUDIO:
                events.append(("progress", done, total))

        result = sync.sync_all(
            FakeCollection(), "https://app.example.com", "t", opener=opener,
            on_progress=on_progress,
        )
        self.assertEqual(len(audio_calls), 2)
        self.assertEqual(result["failures"], [])
        self.assertEqual([event[0] for event in events[:4]],
                         ["progress", "request", "progress", "request"])
        self.assertEqual(events[0][1], 0)
        self.assertEqual(events[2][1], 0)

    def test_unchanged_resync_emits_no_audio_progress(self):
        routes = self._routes(
            sets=[],
            audio=_audio_ok(),
            glossary=_ok(_sentences_page(GLOBAL_DECK, [("g1", "der Arzt")])),
        )
        opener, calls = _router(routes)
        col = FakeCollection()
        sync.sync_all(col, "https://app.example.com", "t", opener=opener)
        calls.clear()
        events = []
        sync.sync_all(
            col, "https://app.example.com", "t", opener=opener,
            on_progress=lambda done, total, label: events.append((done, total))
            if label == sync.PHASE_AUDIO else None,
        )
        self.assertEqual(events, [])
        self.assertFalse(any("/api/anki-sync/audio" in url for url in calls))

    def test_progress_reports_both_phases_with_cumulative_values(self):
        seen = []
        routes = self._routes(
            sets=[SET_A],
            set_handlers={"s1": _ok(_sentences_page(SET_A["deck"], [("wa1", "der Zug")]))},
            audio=_audio_ok(),
            glossary=_ok(_sentences_page(GLOBAL_DECK, [("g1", "der Arzt"), ("g2", "das Brot")])),
        )
        opener, _ = _router(routes)
        sync.sync_all(FakeCollection(), "https://app.example.com", "t", opener=opener,
                      on_progress=lambda d, t, label: seen.append((d, t, label)),
                      deck_totals=[("glossary", 2), ("Travel", 1)])
        labels = [label for _d, _t, label in seen]
        self.assertTrue(any(label == sync.PHASE_NOTES for label in labels))
        self.assertTrue(any(label == sync.PHASE_AUDIO for label in labels))
        self.assertTrue(any("Downloading" in label for label in labels))
        notes = [(d, t) for d, t, label in seen if label == sync.PHASE_NOTES]
        self.assertEqual(notes[-1], (3, 3))  # cumulative across all decks
        audio = [(d, t) for d, t, label in seen if label == sync.PHASE_AUDIO]
        self.assertEqual(audio[-1], (3, 3))  # the three sentences, exact total


class SyncCollectionSetIdTests(unittest.TestCase):
    def test_set_id_scopes_the_guid(self):
        col = FakeCollection()
        payload = _page(SET_A["deck"], [_entry("wa1", "der Zug")])
        sync.sync_collection(col, payload, set_id="s1")
        self.assertEqual(col.notes[0].guid, sync.note_guid("der Zug", set_id="s1"))
        # and the global pull of the same word is a different note
        col2 = FakeCollection()
        sync.sync_collection(col2, _page(GLOBAL_DECK, [_entry("g1", "der Zug")]))
        self.assertNotEqual(col.notes[0].guid, col2.notes[0].guid)


# --- anki-audio-speed: per-sync ?speed= / ?force=1 params, regenerate_audio,
# fetch_preview, result speed note ---


class AnkiAudioSpeedTests(unittest.TestCase):
    def test_pull_sends_speed_and_force_only_when_set(self):
        urls = []

        def opener(req, timeout=None):
            urls.append(req.full_url)
            return FakeRes(json.dumps(make_payload()).encode())

        sync.pull("https://app.example.com", "ga_live_x", opener=opener)
        self.assertNotIn("speed=", urls[0])
        self.assertNotIn("force=", urls[0])
        sync.pull("https://app.example.com", "ga_live_x", opener=opener, speed=0.8, force=True)
        self.assertIn("speed=0.8", urls[1])
        self.assertIn("force=1", urls[1])

    def test_pull_all_forwards_speed_and_force_to_every_page(self):
        from urllib.parse import urlparse, parse_qs
        entries_all = [
            {"id": "w%d" % i, "word": "wort%d" % i, "translation": "t",
             "sentenceTarget": "", "sentenceTrans": "", "audioBase64": None}
            for i in range(3)
        ]
        urls = []

        def opener(req, timeout=None):
            urls.append(req.full_url)
            q = parse_qs(urlparse(req.full_url).query)
            offset = int(q.get("offset", ["0"])[0])
            body = {"lang": "en", "speed": 1.0, "deck": GLOBAL_DECK,
                    "entries": entries_all[offset:offset + 2], "total": 3}
            return FakeRes(json.dumps(body).encode())

        sync.pull_all("https://app.example.com", "t", limit=2, opener=opener, speed=1.2, force=True)
        self.assertEqual(len(urls), 2)
        for u in urls:
            self.assertIn("speed=1.2", u)
            self.assertIn("force=1", u)

    def test_sync_all_forwards_options_to_puga_and_writes(self):
        from unittest import mock
        routes = _standard_routes(sets=[SET_A], set_handlers={"s1": _ok(_page(SET_A["deck"], [_entry("wa1", "der Zug")]))})
        opener, calls = _router(routes)
        col = FakeCollection()
        with mock.patch.object(sync, "sync_notes", wraps=sync.sync_notes) as sn, \
                mock.patch.object(sync, "_pull_set_once", wraps=sync._pull_set_once) as pso:
            sync.sync_all(col, "https://app.example.com", "t", opener=opener,
                          speed=1.2, force=True, regenerate_audio=False)
        glossary_calls = [u for u in calls if "/api/anki-sync/glossary" in u]
        for u in glossary_calls:
            self.assertIn("speed=1.2", u)
            self.assertIn("force=1", u)
        # the set pull carries them too (routed through _pull_set_once)
        self.assertEqual(pso.call_args.kwargs["speed"], 1.2)
        self.assertEqual(pso.call_args.kwargs["force"], True)
        self.assertEqual(pso.call_args.kwargs["regenerate_audio"], False)
        # both note writes got regenerate_audio=False (global first, then the set)
        self.assertEqual([c.kwargs["regenerate_audio"] for c in sn.call_args_list], [False, False])

    def test_regenerate_off_keeps_existing_audio_and_media_but_updates_text(self):
        col = FakeCollection()
        sync.sync_collection(col, make_payload())
        w1 = next(n for n in col.notes if "ga_w1" in n.tags)
        self.assertEqual(dict(zip(sync.FIELD_NAMES, w1.fields))["Audio"], "[sound:ga_w1.mp3]")
        self.assertEqual(col.media.files["ga_w1.mp3"], b"\x01\x02\x03\x04")
        changed = make_payload()
        changed["entries"][0]["sentenceTrans"] = "I am going to the doctor."
        changed["entries"][0]["audioBase64"] = base64.b64encode(b"\x09\x09").decode()
        result = sync.sync_collection(col, changed, regenerate_audio=False)
        self.assertEqual(result["updated"], 2)
        w1 = next(n for n in col.notes if "ga_w1" in n.tags)
        fields = dict(zip(sync.FIELD_NAMES, w1.fields))
        self.assertEqual(fields["Audio"], "[sound:ga_w1.mp3]")  # audio untouched
        self.assertEqual(fields["SentenceTrans"], "I am going to the doctor.")  # text updated
        self.assertEqual(col.media.files["ga_w1.mp3"], b"\x01\x02\x03\x04")  # media not rewritten

    def test_regenerate_on_by_default_rewrites_audio(self):
        col = FakeCollection()
        sync.sync_collection(col, make_payload())
        changed = make_payload()
        changed["entries"][0]["audioBase64"] = base64.b64encode(b"\x09\x09").decode()
        result = sync.sync_collection(col, changed)
        self.assertEqual(result["updated"], 2)
        self.assertEqual(col.media.files["ga_w1.mp3"], b"\x09\x09")

    def test_regenerate_replaces_existing_media_under_the_same_name(self):
        # The backend's write_data renames on a name conflict instead of
        # overwriting, and media sync only uploads files whose media-DB entry
        # changed — so write_media must trash the old file through the media
        # API first, or the note keeps the old sound and mobile never gets it.
        col = FakeCollection()
        sync.sync_collection(col, make_payload())
        self.assertEqual(col.media.files["ga_w1.mp3"], b"\x01\x02\x03\x04")
        changed = make_payload()
        changed["entries"][0]["audioBase64"] = base64.b64encode(b"\x09\x09").decode()
        sync.sync_collection(col, changed)
        self.assertEqual(col.media.files["ga_w1.mp3"], b"\x09\x09")  # same name, new bytes
        self.assertNotIn("ga_w1_2.mp3", col.media.files)  # no renamed duplicate
        self.assertEqual(col.media.trashed, ["ga_w1.mp3"])  # old file removed via the media API

    def test_new_note_gets_audio_even_when_regenerate_off(self):
        col = FakeCollection()
        sync.sync_collection(col, make_payload())
        entries = make_entries() + [{
            "id": "w3", "word": "die Apotheke", "translation": "pharmacy",
            "sentenceTarget": "Ich gehe zur Apotheke.", "sentenceTrans": "",
            "audioBase64": base64.b64encode(b"\x07").decode(),
        }]
        result = sync.sync_collection(col, make_payload(entries), regenerate_audio=False)
        self.assertEqual(result["added"], 1)
        self.assertEqual(result["updated"], 2)
        self.assertEqual(col.media.files["ga_w3.mp3"], b"\x07")

    def test_fetch_preview_returns_bytes_and_sends_speed(self):
        seen = {}

        def opener(req, timeout=None):
            seen["url"] = req.full_url
            seen["auth"] = req.get_header("Authorization")
            return FakeRes(b"\x01\x02\x03")

        data = sync.fetch_preview("https://app.example.com/", "ga_live_x", 0.8, opener=opener)
        self.assertEqual(data, b"\x01\x02\x03")
        self.assertEqual(seen["url"], "https://app.example.com/api/anki-sync/preview?speed=0.8")
        self.assertEqual(seen["auth"], "Bearer ga_live_x")

    def test_fetch_preview_error_mapping(self):
        def err(code, body=b"{}"):
            def opener(req, timeout=None):
                raise urllib.error.HTTPError(req.full_url, code, "err", {}, io.BytesIO(body))
            return opener

        with self.assertRaises(sync.TokenInvalidError):
            sync.fetch_preview("https://app.example.com", "ga_live_x", 1, opener=err(401))
        with self.assertRaises(sync.SyncError) as ctx:
            sync.fetch_preview("https://app.example.com", "ga_live_x", 1, opener=err(404))
        self.assertIn("does not offer audio preview", str(ctx.exception))
        outdated = json.dumps({"error": {"code": "ANKI_SYNC_ADDON_OUTDATED", "message": "update first"}}).encode()
        with self.assertRaises(sync.AddonOutdatedError) as ctx2:
            sync.fetch_preview("https://app.example.com", "ga_live_x", 1, opener=err(426, outdated))
        self.assertIn("update first", str(ctx2.exception))

        def offline(req, timeout=None):
            raise urllib.error.URLError("no route")

        with self.assertRaises(sync.SyncError) as ctx3:
            sync.fetch_preview("https://app.example.com", "ga_live_x", 1, opener=offline)
        self.assertIn("Could not reach the server", str(ctx3.exception))

    def test_result_message_notes_speed_only_when_given(self):
        col = FakeCollection()
        res = sync.sync_collection(col, make_payload())
        base = sync.result_message(res)
        self.assertNotIn("created at", base)
        with_speed = sync.result_message(res, speed=0.8)
        self.assertIn("Audio for this sync was created at 0.8×.", with_speed)

    def test_speed_presets_match_the_app_pills(self):
        self.assertEqual(sync.SPEED_PRESETS, {"slow": 0.8, "normal": 1.0, "fast": 1.2})


class DialogImportTests(unittest.TestCase):
    def test_dialog_module_imports_without_anki(self):
        # anki-audio-speed: dialog.py must stay importable in the test env (no
        # aqt) exactly like sync.py; the Qt class exists only when Qt is there.
        import dialog

        self.assertFalse(dialog.QT_AVAILABLE)
        self.assertFalse(hasattr(dialog, "SyncOptionsDialog"))
        self.assertTrue(callable(dialog._play_preview_file) or not dialog.QT_AVAILABLE)
        # playback-end detection helper exists and is safe without Qt
        self.assertFalse(dialog._preview_is_playing())


# --- anki-sync-tts-mistral: pull_count + ProgressTracker for determinate progress ---


class PullCountTests(unittest.TestCase):
    def test_pull_count_sends_count_only_param(self):
        seen = {}

        def opener(req, timeout=None):
            seen["url"] = req.full_url
            return FakeRes(json.dumps({"total": 42, "deck": "d"}).encode())

        result = sync.pull_count("https://app.example.com", "t", opener=opener)
        self.assertEqual(result, 42)
        self.assertIn("count_only=1", seen["url"])

    def test_pull_count_with_set_id(self):
        seen = {}

        def opener(req, timeout=None):
            seen["url"] = req.full_url
            return FakeRes(json.dumps({"total": 10}).encode())

        sync.pull_count("https://app.example.com", "t", opener=opener, set_id="s1")
        self.assertIn("count_only=1", seen["url"])
        self.assertIn("set=s1", seen["url"])

    def test_pull_count_404_returns_none(self):
        def opener(req, timeout=None):
            raise urllib.error.HTTPError(req.full_url, 404, "Not Found", {}, io.BytesIO(b"{}"))

        self.assertIsNone(sync.pull_count("https://old.example.com", "t", opener=opener))

    def test_pull_count_401_raises_token_invalid(self):
        def opener(req, timeout=None):
            raise urllib.error.HTTPError(req.full_url, 401, "Unauthorized", {}, io.BytesIO(b"{}"))

        with self.assertRaises(sync.TokenInvalidError):
            sync.pull_count("https://app.example.com", "revoked", opener=opener)


class ProgressTrackerTests(unittest.TestCase):
    def test_single_deck_progress_maps_directly(self):
        tracker = sync.ProgressTracker([("glossary", 100)])
        calls = []
        cb = tracker.wrap(lambda d, t, l: calls.append((d, t, l)))
        cb(0, 100, "Downloading glossary…")
        cb(50, 100, "Downloading glossary…")
        cb(100, 100, "Downloading glossary…")
        self.assertEqual(calls, [(0, 100, "Downloading glossary…"),
                                  (50, 100, "Downloading glossary…"),
                                  (100, 100, "Downloading glossary…")])

    def test_multi_deck_progress_accumulates(self):
        tracker = sync.ProgressTracker([("glossary", 80), ("Travel", 50), ("Food", 30)])
        calls = []
        cb = tracker.wrap(lambda d, t, l: calls.append((d, t, l)))
        # Global glossary: 0→80
        cb(0, 80, "Downloading glossary…")
        cb(80, 80, "Downloading glossary…")
        cb(0, 80, "Writing glossary…")
        cb(80, 80, "Writing glossary…")
        # Travel set: 0→50 (overall should be 80→130)
        cb(0, 50, "Downloading Travel…")
        cb(50, 50, "Downloading Travel…")
        # Food set: 0→30 (overall should be 130→160)
        cb(0, 30, "Downloading Food…")
        cb(30, 30, "Downloading Food…")
        # Verify overall progress is cumulative
        self.assertEqual(calls[0], (0, 160, "Downloading glossary…"))
        self.assertEqual(calls[1], (80, 160, "Downloading glossary…"))
        # After glossary completes and Travel starts, overall should include glossary's 80
        travel_start = next(c for c in calls if "Travel" in c[2])
        self.assertEqual(travel_start[0], 80)  # 80 (glossary done) + 0 (travel just started)
        self.assertEqual(travel_start[1], 160)
        # Final call should be at grand total
        self.assertEqual(calls[-1], (160, 160, "Downloading Food…"))

    def test_progress_capped_at_grand_total(self):
        tracker = sync.ProgressTracker([("glossary", 10)])
        calls = []
        cb = tracker.wrap(lambda d, t, l: calls.append((d, t)))
        cb(15, 10, "Downloading glossary…")  # done > total (shouldn't happen but cap it)
        self.assertEqual(calls[0][0], 10)  # capped at grand_total

    def test_extract_deck_from_labels(self):
        tracker = sync.ProgressTracker([])
        self.assertEqual(tracker._extract_deck("Downloading glossary…"), "glossary")
        self.assertEqual(tracker._extract_deck("Writing Travel…"), "Travel")
        self.assertEqual(tracker._extract_deck("Downloading przymiotniki pozytywne…"), "przymiotniki pozytywne")
        self.assertIsNone(tracker._extract_deck(None))
        self.assertIsNone(tracker._extract_deck(""))


class ProgressUnitTests(unittest.TestCase):
    def test_progress_unit_matches_phase(self):
        self.assertEqual(sync.PHASE_ARCHIVE, "Checking archive changes…")
        cases = [
            (sync.PHASE_MIGRATION, "phases"),
            (sync.PHASE_ARCHIVE, "entries"),
            (sync.PHASE_NOTES, "cards"),
            (sync.PHASE_AUDIO, "cards"),
            ("Downloading Travel…", "cards"),
            (None, "cards"),
        ]
        for label, expected in cases:
            with self.subTest(label=label):
                self.assertEqual(sync._progress_unit(label), expected)


# --- security hardening 2026-12-27: findings F-1/F-2/F-3 + HTTPS enforcement ---


class SanitizeEntryIdTests(unittest.TestCase):
    """F-1/F-2: entry ids from the server are validated before use in
    filenames, [sound: tags and Anki search queries."""

    def test_valid_ids_pass_through_unchanged(self):
        for vid in ["w1", "abc-123", "word_2", "A1b2_C3-d4", "x"]:
            self.assertEqual(sync.sanitize_entry_id(vid), vid)

    def test_path_traversal_ids_are_rejected(self):
        for bad in ["../etc/passwd", "..", "a/b", "a\\b", "/etc", "..\\..\\x"]:
            with self.assertRaises(sync.SyncError):
                sync.sanitize_entry_id(bad)

    def test_html_injection_ids_are_rejected(self):
        for bad in ["<script>", 'x"><img', "'><script", "a<b>", "x onerror=alert(1)"]:
            with self.assertRaises(sync.SyncError):
                sync.sanitize_entry_id(bad)

    def test_empty_and_non_string_ids_are_rejected(self):
        for bad in ["", None, 123, ["x"]]:
            with self.assertRaises(sync.SyncError):
                sync.sanitize_entry_id(bad)

    def test_sync_skips_entries_with_invalid_ids(self):
        entries = make_entries()
        entries[0]["id"] = "../../evil"  # path traversal attempt
        col = FakeCollection()
        result = sync.sync_collection(col, make_payload(entries))
        # The valid entry still syncs; the invalid one is skipped.
        self.assertEqual(result["added"], 1)
        self.assertEqual(result["skipped_invalid"], 1)
        self.assertEqual(len(col.notes), 1)
        # No file was written for the malicious id.
        self.assertNotIn("ga_../../evil.mp3", col.media.files)
        for fname in col.media.files:
            self.assertNotIn("..", fname)
            self.assertNotIn("/", fname)

    def test_result_message_shows_skipped_invalid_count(self):
        result = {"deck": "genau.academy::German::2026-11-10", "total": 5,
                  "added": 3, "updated": 1, "already_present": 0,
                  "skipped_audio": 0, "skipped_invalid": 1}
        msg = sync.result_message(result)
        self.assertIn("1 skipped (invalid id)", msg)


class ValidateServerUrlTests(unittest.TestCase):
    """HTTPS enforcement: production must use https://; http:// is only
    allowed in DEV mode for localhost."""

    def test_https_urls_are_accepted(self):
        self.assertEqual(
            sync.validate_server_url("https://app.example.com/"),
            "https://app.example.com",
        )
        self.assertEqual(
            sync.validate_server_url("https://app.example.com"),
            "https://app.example.com",
        )

    def test_http_is_rejected_without_dev_mode(self):
        with self.assertRaises(sync.InsecureURLError) as ctx:
            sync.validate_server_url("http://app.example.com")
        self.assertIn("https://", str(ctx.exception))

    def test_http_localhost_rejected_without_dev_mode(self):
        with self.assertRaises(sync.InsecureURLError):
            sync.validate_server_url("http://localhost:3000")

    def test_http_localhost_accepted_with_dev_mode(self):
        self.assertEqual(
            sync.validate_server_url("http://localhost:3000", dev_mode=True),
            "http://localhost:3000",
        )
        self.assertEqual(
            sync.validate_server_url("http://127.0.0.1:3000/", dev_mode=True),
            "http://127.0.0.1:3000",
        )

    def test_http_non_localhost_rejected_even_with_dev_mode(self):
        with self.assertRaises(sync.InsecureURLError) as ctx:
            sync.validate_server_url("http://192.168.1.50:3000", dev_mode=True)
        self.assertIn("localhost", str(ctx.exception))

    def test_empty_url_is_rejected(self):
        with self.assertRaises(sync.InsecureURLError):
            sync.validate_server_url("")

    def test_non_http_scheme_is_rejected(self):
        with self.assertRaises(sync.InsecureURLError):
            sync.validate_server_url("ftp://app.example.com")


class TokenExpiredTests(unittest.TestCase):
    """Token expiry: the server returns ANKI_SYNC_TOKEN_EXPIRED for expired
    tokens — the add-on must distinguish this from a plain invalid token."""

    def _expired_opener(self, req, timeout=None):
        body = json.dumps({"error": {"code": "ANKI_SYNC_TOKEN_EXPIRED",
                                     "message": "Token expired on 2027-01-01."}}).encode()
        raise urllib.error.HTTPError(req.full_url, 401, "Unauthorized", {}, io.BytesIO(body))

    def test_pull_401_with_expired_code_raises_token_expired(self):
        with self.assertRaises(sync.TokenExpiredError) as ctx:
            sync.pull("https://app.example.com", "old_token", opener=self._expired_opener)
        self.assertIn("expired", str(ctx.exception).lower())

    def test_pull_401_without_code_raises_token_invalid(self):
        def opener(req, timeout=None):
            raise urllib.error.HTTPError(req.full_url, 401, "Unauthorized", {}, io.BytesIO(b"{}"))

        with self.assertRaises(sync.TokenInvalidError):
            sync.pull("https://app.example.com", "bad", opener=opener)
        # TokenExpiredError is a subclass of SyncError, not TokenInvalidError.
        with self.assertRaises(sync.TokenInvalidError):
            sync.pull("https://app.example.com", "bad", opener=opener)

    def test_pull_sets_401_with_expired_code_raises_token_expired(self):
        with self.assertRaises(sync.TokenExpiredError):
            sync.pull_sets("https://app.example.com", "old", opener=self._expired_opener)

    def test_pull_count_401_with_expired_code_raises_token_expired(self):
        with self.assertRaises(sync.TokenExpiredError):
            sync.pull_count("https://app.example.com", "old", opener=self._expired_opener)

    def test_token_expired_propagates_through_sync_all(self):
        def opener(req, timeout=None):
            body = json.dumps({"error": {"code": "ANKI_SYNC_TOKEN_EXPIRED"}}).encode()
            raise urllib.error.HTTPError(req.full_url, 401, "Unauthorized", {}, io.BytesIO(body))

        col = FakeCollection()
        with self.assertRaises(sync.TokenExpiredError):
            sync.sync_all(col, "https://app.example.com", "old", opener=opener)


class ErrorMessageEscapingTests(unittest.TestCase):
    """F-3: server-provided error messages are HTML-escaped before display."""

    def test_addon_outdated_message_is_html_escaped(self):
        body = json.dumps({"error": {"code": "ANKI_SYNC_ADDON_OUTDATED",
                                     "message": "Update to 1.4.0 <script>alert(1)</script>"}}).encode()

        def opener(req, timeout=None):
            raise urllib.error.HTTPError(req.full_url, 426, "Upgrade Required", {}, io.BytesIO(body))

        with self.assertRaises(sync.AddonOutdatedError) as ctx:
            sync.pull("https://app.example.com", "t", opener=opener)
        msg = str(ctx.exception)
        self.assertNotIn("<script>", msg)
        self.assertIn("&lt;script&gt;", msg)

    def test_token_expired_message_is_html_escaped(self):
        body = json.dumps({"error": {"code": "ANKI_SYNC_TOKEN_EXPIRED",
                                     "message": "Expired <img src=x onerror=alert(1)>"}}).encode()

        def opener(req, timeout=None):
            raise urllib.error.HTTPError(req.full_url, 401, "Unauthorized", {}, io.BytesIO(body))

        with self.assertRaises(sync.TokenExpiredError) as ctx:
            sync.pull("https://app.example.com", "t", opener=opener)
        msg = str(ctx.exception)
        self.assertNotIn("<img", msg)
        self.assertIn("&lt;img", msg)


# anki-archive-sync (plan task 1): fake collection suspend/delete support
class FakeCollectionSuspendDeleteTests(unittest.TestCase):
    def _make_col_with_note(self):
        col = FakeCollection()
        model = col.models.new("genau.academy")
        for name in ["Word", "Translation", "SentenceTarget", "SentenceTrans", "Audio"]:
            col.models.add_field(model, col.models.new_field(name))
        for tmpl in [{"Name": "t1", "Front": "f", "Back": "b"},
                     {"Name": "t2", "Front": "f2", "Back": "b2"}]:
            t = col.models.new_template(tmpl["Name"])
            t["qfmt"] = tmpl["Front"]
            t["afmt"] = tmpl["Back"]
            col.models.add_template(model, t)
        col.models.add_dict(model)
        note = col.new_note(model)
        note.tags = ["ga_w1"]
        col.add_note(note, 1)
        return col, note

    def test_fake_card_has_suspended_attribute(self):
        col, note = self._make_col_with_note()
        card = note.cards()[0]
        self.assertFalse(card.suspended)

    def test_sched_suspend_cards_sets_suspended(self):
        col, note = self._make_col_with_note()
        card_ids = [c.id for c in note.cards()]
        col.sched.suspend_cards(card_ids)
        for card in note.cards():
            self.assertTrue(card.suspended)

    def test_sched_unsuspend_cards_clears_suspended(self):
        col, note = self._make_col_with_note()
        card_ids = [c.id for c in note.cards()]
        col.sched.suspend_cards(card_ids)
        col.sched.unsuspend_cards(card_ids)
        for card in note.cards():
            self.assertFalse(card.suspended)

    def test_remove_notes_removes_notes_and_cards(self):
        col, note = self._make_col_with_note()
        self.assertEqual(len(col.notes), 1)
        col.remove_notes([note.id])
        self.assertEqual(len(col.notes), 0)


# anki-archive-sync (plan task 2): pull_archived() and pull_archived_all()
class PullArchivedTests(unittest.TestCase):
    class _Res(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def _make_opener(self, responses):
        """responses: list of (status, payload) tuples. Each call to the
        opener returns the next response in order."""
        calls = []

        def opener(req, timeout=None):
            calls.append(req.full_url)
            idx = len(calls) - 1
            if idx >= len(responses):
                raise AssertionError("unexpected extra call: %s" % req.full_url)
            status, payload = responses[idx]
            if status is not None:
                raise urllib.error.HTTPError(
                    req.full_url, status, "err", {},
                    io.BytesIO(json.dumps(payload or {}).encode()))
            return self._Res(json.dumps(payload or {}).encode())

        return opener, calls

    def test_pull_archived_single_page(self):
        payload = {
            "sets": [{"id": "s1", "archivedAt": 1234}],
            "words": [{"id": "w1", "setId": None, "archivedAt": 1234}],
            "tombstones": [],
            "total": 1,
        }
        opener, calls = self._make_opener([(None, payload)])
        result = sync.pull_archived("https://app.example.com/", "tok",
                                    opener=opener, addon_version="1.5.0")
        self.assertEqual(result, payload)
        self.assertEqual(len(calls), 1)
        self.assertIn("/api/anki-sync/archived", calls[0])

    def test_pull_archived_404_returns_none(self):
        opener, calls = self._make_opener([(404, {})])
        result = sync.pull_archived("https://app.example.com/", "tok",
                                    opener=opener)
        self.assertIsNone(result)

    def test_pull_archived_401_raises(self):
        opener, calls = self._make_opener([
            (401, {"error": {"code": "ANKI_SYNC_TOKEN_INVALID"}}),
        ])
        with self.assertRaises(sync.TokenInvalidError):
            sync.pull_archived("https://app.example.com/", "tok",
                               opener=opener)

    def test_pull_archived_set_id_param(self):
        payload = {"sets": [], "words": [], "tombstones": [], "total": 0}
        opener, calls = self._make_opener([(None, payload)])
        sync.pull_archived("https://app.example.com/", "tok",
                           opener=opener, set_id="s1")
        self.assertIn("set=s1", calls[0])

    def test_pull_archived_offset_limit_params(self):
        payload = {"sets": [], "words": [], "tombstones": [], "total": 0}
        opener, calls = self._make_opener([(None, payload)])
        sync.pull_archived("https://app.example.com/", "tok",
                           opener=opener, offset=50, limit=200)
        self.assertIn("offset=50", calls[0])
        self.assertIn("limit=200", calls[0])

    def test_pull_archived_all_single_page(self):
        payload = {
            "sets": [{"id": "s1", "archivedAt": 1234}],
            "words": [{"id": "w1", "setId": None, "archivedAt": 1234}],
            "tombstones": [{"entryId": "w9", "scope": "global", "deletedAt": 1234}],
            "total": 1,
        }
        opener, calls = self._make_opener([(None, payload)])
        result = sync.pull_archived_all("https://app.example.com/", "tok",
                                        opener=opener)
        self.assertEqual(result["sets"], payload["sets"])
        self.assertEqual(result["words"], payload["words"])
        self.assertEqual(result["tombstones"], payload["tombstones"])
        self.assertEqual(result["total"], 1)
        self.assertEqual(len(calls), 1)

    def test_pull_archived_all_multi_page_words_only(self):
        """Server paginates words only. sets/tombstones on later pages are
        ignored. words accumulate across pages."""
        page1 = {
            "sets": [{"id": "s1", "archivedAt": 1234}],
            "words": [{"id": "w1", "setId": None, "archivedAt": 1234},
                      {"id": "w2", "setId": None, "archivedAt": 1234}],
            "tombstones": [{"entryId": "t1", "scope": "global", "deletedAt": 1234}],
            "total": 3,
        }
        page2 = {
            "sets": [{"id": "s1", "archivedAt": 1234}],  # repeated, ignored
            "words": [{"id": "w3", "setId": None, "archivedAt": 1234}],
            "tombstones": [{"entryId": "t1", "scope": "global", "deletedAt": 1234}],  # repeated, ignored
            "total": 3,
        }
        opener, calls = self._make_opener([(None, page1), (None, page2)])
        result = sync.pull_archived_all("https://app.example.com/", "tok",
                                        opener=opener, page_size=2)
        self.assertEqual(len(result["words"]), 3)
        self.assertEqual([w["id"] for w in result["words"]], ["w1", "w2", "w3"])
        # sets and tombstones from first page only
        self.assertEqual(len(result["sets"]), 1)
        self.assertEqual(len(result["tombstones"]), 1)
        self.assertEqual(len(calls), 2)
        self.assertIn("offset=0", calls[0])
        self.assertIn("offset=2", calls[1])

    def test_pull_archived_all_404_returns_none(self):
        opener, calls = self._make_opener([(404, {})])
        result = sync.pull_archived_all("https://app.example.com/", "tok",
                                        opener=opener)
        self.assertIsNone(result)

    def test_pull_archived_all_stops_on_empty_page(self):
        page1 = {
            "sets": [], "words": [{"id": "w1", "setId": None, "archivedAt": 1}],
            "tombstones": [], "total": 5,
        }
        page2 = {"sets": [], "words": [], "tombstones": [], "total": 5}
        opener, calls = self._make_opener([(None, page1), (None, page2)])
        result = sync.pull_archived_all("https://app.example.com/", "tok",
                                        opener=opener, page_size=1)
        self.assertEqual(len(result["words"]), 1)
        self.assertEqual(len(calls), 2)

    def test_pull_archived_all_reports_single_page_counts(self):
        payload = {
            "sets": [],
            "words": [{"id": "w1"}],
            "tombstones": [{"entryId": "t1"}],
            "total": 1,
        }
        opener, _ = self._make_opener([(None, payload)])
        progress = []
        result = sync.pull_archived_all(
            "https://app.example.com/", "tok", opener=opener,
            on_progress=lambda done, total: progress.append((done, total)),
        )
        self.assertEqual(progress, [(1, 2)])
        self.assertEqual(result["total"], 1)

    def test_pull_archived_all_reports_pages_with_first_tombstones(self):
        page1 = {
            "sets": [],
            "words": [{"id": "w1"}, {"id": "w2"}],
            "tombstones": [{"entryId": "t1"}],
            "total": 3,
        }
        page2 = {
            "sets": [],
            "words": [{"id": "w3"}],
            "tombstones": [{"entryId": "t1"}],
            "total": 3,
        }
        opener, _ = self._make_opener([(None, page1), (None, page2)])
        progress = []
        result = sync.pull_archived_all(
            "https://app.example.com/", "tok", opener=opener, page_size=2,
            on_progress=lambda done, total: progress.append((done, total)),
        )
        self.assertEqual(progress, [(2, 4), (3, 4)])
        self.assertEqual([word["id"] for word in result["words"]], ["w1", "w2", "w3"])
        self.assertEqual(len(result["tombstones"]), 1)

    def test_pull_archived_all_reports_tombstone_only_payload(self):
        payload = {
            "sets": [], "words": [],
            "tombstones": [{"entryId": "t1"}, {"entryId": "t2"}],
            "total": 0,
        }
        opener, _ = self._make_opener([(None, payload)])
        progress = []
        sync.pull_archived_all(
            "https://app.example.com/", "tok", opener=opener,
            on_progress=lambda done, total: progress.append((done, total)),
        )
        self.assertEqual(progress, [(0, 2)])

    def test_pull_archived_all_does_not_report_empty_or_404(self):
        cases = [
            ((None, {"sets": [], "words": [], "tombstones": [], "total": 0}), False),
            ((404, {}), True),
        ]
        for response, is_404 in cases:
            with self.subTest(is_404=is_404):
                opener, _ = self._make_opener([response])
                progress = []
                result = sync.pull_archived_all(
                    "https://app.example.com/", "tok", opener=opener,
                    on_progress=lambda done, total: progress.append((done, total)),
                )
                self.assertEqual(progress, [])
                self.assertEqual(result is None, is_404)

    def test_pull_archived_all_missing_total_uses_accumulated_words(self):
        payload = {
            "sets": [], "words": [{"id": "w1"}, {"id": "w2"}],
            "tombstones": [{"entryId": "t1"}],
        }
        opener, _ = self._make_opener([(None, payload)])
        progress = []
        result = sync.pull_archived_all(
            "https://app.example.com/", "tok", opener=opener,
            on_progress=lambda done, total: progress.append((done, total)),
        )
        self.assertEqual(progress, [(2, 3)])
        self.assertIsNone(result["total"])

    def test_pull_archived_all_does_not_report_later_empty_page(self):
        page1 = {
            "sets": [], "words": [{"id": "w1"}],
            "tombstones": [], "total": 2,
        }
        page2 = {
            "sets": [], "words": [],
            "tombstones": [{"entryId": "t1"}], "total": 2,
        }
        opener, _ = self._make_opener([(None, page1), (None, page2)])
        progress = []
        sync.pull_archived_all(
            "https://app.example.com/", "tok", opener=opener, page_size=1,
            on_progress=lambda done, total: progress.append((done, total)),
        )
        self.assertEqual(progress, [(1, 2)])


# anki-archive-sync (plan task 3): collection operation helpers
class CollectionHelperTests(unittest.TestCase):
    def _make_col_with_note(self, tags=None):
        col = FakeCollection()
        model = col.models.new("genau.academy")
        for name in ["Word", "Translation", "SentenceTarget", "SentenceTrans", "Audio"]:
            col.models.add_field(model, col.models.new_field(name))
        for tmpl in [{"Name": "t1", "Front": "f", "Back": "b"},
                     {"Name": "t2", "Front": "f2", "Back": "b2"}]:
            t = col.models.new_template(tmpl["Name"])
            t["qfmt"] = tmpl["Front"]
            t["afmt"] = tmpl["Back"]
            col.models.add_template(model, t)
        col.models.add_dict(model)
        note = col.new_note(model)
        note.tags = tags or ["ga_w1"]
        col.add_note(note, 1)
        return col, note

    def test_archive_suspend_tag_constant(self):
        self.assertEqual(sync.ARCHIVE_SUSPEND_TAG, "ga_arch_suspended")

    def test_suspend_note_cards_suspends_all_cards(self):
        col, note = self._make_col_with_note()
        sync.suspend_note_cards(col, note)
        for card in note.cards():
            self.assertTrue(card.suspended)

    def test_unsuspend_note_cards_unsuspends_all_cards(self):
        col, note = self._make_col_with_note()
        sync.suspend_note_cards(col, note)
        sync.unsuspend_note_cards(col, note)
        for card in note.cards():
            self.assertFalse(card.suspended)

    def test_delete_notes_by_tag_removes_matching_notes(self):
        col, note = self._make_col_with_note(tags=["ga_w1"])
        # Create a second note with a different id in the same collection
        model = col.models.by_name("genau.academy")
        note2 = col.new_note(model)
        note2.tags = ["ga_w2"]
        col.add_note(note2, 1)
        self.assertEqual(len(col.notes), 2)
        count = sync.delete_notes_by_tag(col, "ga_w1")
        self.assertEqual(count, 1)
        self.assertEqual(len(col.notes), 1)
        self.assertEqual(col.notes[0].tags, ["ga_w2"])

    def test_delete_notes_by_tag_no_match_returns_zero(self):
        col, note = self._make_col_with_note(tags=["ga_w1"])
        count = sync.delete_notes_by_tag(col, "ga_nonexistent")
        self.assertEqual(count, 0)
        self.assertEqual(len(col.notes), 1)


# anki-archive-sync (plan task 4): apply_archive_signal()
class ApplyArchiveSignalTests(unittest.TestCase):
    def _make_col_with_notes(self, tag_ids):
        """tag_ids: list of entry ids like ['w1', 'w2']. Creates a note
        for each with the ga_<id> tag."""
        col = FakeCollection()
        model = col.models.new("genau.academy")
        for name in ["Word", "Translation", "SentenceTarget", "SentenceTrans", "Audio"]:
            col.models.add_field(model, col.models.new_field(name))
        for tmpl in [{"Name": "t1", "Front": "f", "Back": "b"}]:
            t = col.models.new_template(tmpl["Name"])
            t["qfmt"] = tmpl["Front"]
            t["afmt"] = tmpl["Back"]
            col.models.add_template(model, t)
        col.models.add_dict(model)
        for eid in tag_ids:
            note = col.new_note(model)
            note.tags = ["ga_%s" % eid]
            col.add_note(note, 1)
        return col

    def test_word_archived_suspends_cards_and_adds_tracking_tag(self):
        col = self._make_col_with_notes(["w1"])
        payload = {
            "sets": [],
            "words": [{"id": "w1", "setId": None, "archivedAt": 1234}],
            "tombstones": [],
            "total": 1,
        }
        result = sync.apply_archive_signal(col, payload)
        self.assertEqual(result["suspended"], 1)
        self.assertEqual(result["deleted"], 0)
        self.assertEqual(result["skipped"], 0)
        note = col.notes[0]
        for card in note.cards():
            self.assertTrue(card.suspended)
        self.assertIn("ga_arch_suspended", note.tags)

    def test_global_tombstone_deletes_note(self):
        col = self._make_col_with_notes(["w1"])
        payload = {
            "sets": [],
            "words": [],
            "tombstones": [{"entryId": "w1", "scope": "global", "deletedAt": 1234}],
            "total": 1,
        }
        result = sync.apply_archive_signal(col, payload)
        self.assertEqual(result["suspended"], 0)
        self.assertEqual(result["deleted"], 1)
        self.assertEqual(result["skipped"], 0)
        self.assertEqual(len(col.notes), 0)

    def test_set_tombstone_suspends_not_deletes(self):
        col = self._make_col_with_notes(["w1"])
        payload = {
            "sets": [],
            "words": [],
            "tombstones": [{"entryId": "w1", "scope": "set:s1", "deletedAt": 1234}],
            "total": 1,
        }
        result = sync.apply_archive_signal(col, payload)
        self.assertEqual(result["suspended"], 1)
        self.assertEqual(result["deleted"], 0)
        self.assertEqual(result["skipped"], 0)
        self.assertEqual(len(col.notes), 1)
        note = col.notes[0]
        for card in note.cards():
            self.assertTrue(card.suspended)
        self.assertIn("ga_arch_suspended", note.tags)

    def test_invalid_entry_id_skipped(self):
        col = self._make_col_with_notes(["w1"])
        payload = {
            "sets": [],
            "words": [{"id": "bad/id!", "setId": None, "archivedAt": 1234}],
            "tombstones": [],
            "total": 1,
        }
        result = sync.apply_archive_signal(col, payload)
        self.assertEqual(result["suspended"], 0)
        self.assertEqual(result["deleted"], 0)
        self.assertEqual(result["skipped"], 1)
        # w1 note is untouched
        note = col.notes[0]
        for card in note.cards():
            self.assertFalse(card.suspended)

    def test_tombstone_for_nonexistent_note_skipped(self):
        col = self._make_col_with_notes(["w1"])
        payload = {
            "sets": [],
            "words": [],
            "tombstones": [{"entryId": "w999", "scope": "global", "deletedAt": 1234}],
            "total": 1,
        }
        result = sync.apply_archive_signal(col, payload)
        self.assertEqual(result["suspended"], 0)
        self.assertEqual(result["deleted"], 0)
        self.assertEqual(result["skipped"], 1)
        self.assertEqual(len(col.notes), 1)

    def test_legacy_lls_tag_found(self):
        col = self._make_col_with_notes([])
        model = col.models.by_name("genau.academy")
        note = col.new_note(model)
        note.tags = ["lls_w1"]
        col.add_note(note, 1)
        payload = {
            "sets": [],
            "words": [{"id": "w1", "setId": None, "archivedAt": 1234}],
            "tombstones": [],
            "total": 1,
        }
        result = sync.apply_archive_signal(col, payload)
        self.assertEqual(result["suspended"], 1)
        for card in note.cards():
            self.assertTrue(card.suspended)
        self.assertIn("ga_arch_suspended", note.tags)

    def test_set_word_with_setId_suspends_matching_note(self):
        """AC2: archived payload word with setId suspends the matching
        set-word note. The setId is informational — lookup is by ga_<id>
        tag regardless."""
        col = self._make_col_with_notes(["w1"])
        payload = {
            "sets": [{"id": "s1", "archivedAt": 1234}],
            "words": [{"id": "w1", "setId": "s1", "archivedAt": 1234}],
            "tombstones": [],
            "total": 1,
        }
        result = sync.apply_archive_signal(col, payload)
        self.assertEqual(result["suspended"], 1)
        note = col.notes[0]
        for card in note.cards():
            self.assertTrue(card.suspended)
        self.assertIn("ga_arch_suspended", note.tags)

    def test_whole_set_archived_suspends_all_word_notes(self):
        """AC3: archived payload for a whole set suspends all affected
        word notes. The server cascades set archival to words, so all
        word ids appear in the words array."""
        col = self._make_col_with_notes(["w1", "w2", "w3"])
        payload = {
            "sets": [{"id": "s1", "archivedAt": 1234}],
            "words": [
                {"id": "w1", "setId": "s1", "archivedAt": 1234},
                {"id": "w2", "setId": "s1", "archivedAt": 1234},
                {"id": "w3", "setId": "s1", "archivedAt": 1234},
            ],
            "tombstones": [],
            "total": 3,
        }
        result = sync.apply_archive_signal(col, payload)
        self.assertEqual(result["suspended"], 3)
        self.assertEqual(result["deleted"], 0)
        for note in col.notes:
            for card in note.cards():
                self.assertTrue(card.suspended)
            self.assertIn("ga_arch_suspended", note.tags)

    def test_archived_note_with_multiple_cards_counts_once(self):
        col = self._make_col_with_notes(["w1"])
        note = col.notes[0]
        first_card = note.cards()[0]
        note._cards.append(FakeCard(col._next_id, first_card.did, ord=1))
        col._next_id += 1
        payload = {
            "sets": [],
            "words": [{"id": "w1", "setId": None, "archivedAt": 1234}],
            "tombstones": [],
            "total": 1,
        }

        result = sync.apply_archive_signal(col, payload)

        self.assertEqual(len(note.cards()), 2)
        self.assertEqual(result["archived_notes"], 1)
        self.assertTrue(all(card.suspended for card in note.cards()))

    def test_multiple_archived_notes_count_unique_notes(self):
        col = self._make_col_with_notes(["w1", "w2"])
        payload = {
            "sets": [],
            "words": [
                {"id": "w1", "setId": None, "archivedAt": 1234},
                {"id": "w2", "setId": None, "archivedAt": 1234},
            ],
            "tombstones": [],
            "total": 2,
        }

        result = sync.apply_archive_signal(col, payload)

        self.assertEqual(result["archived_notes"], 2)

    def test_duplicate_archive_entries_count_note_once(self):
        col = self._make_col_with_notes(["w1"])
        payload = {
            "sets": [],
            "words": [
                {"id": "w1", "setId": None, "archivedAt": 1234},
                {"id": "w1", "setId": None, "archivedAt": 1234},
            ],
            "tombstones": [],
            "total": 2,
        }

        result = sync.apply_archive_signal(col, payload)

        self.assertEqual(result["archived_notes"], 1)

    def test_manual_unsuspend_resuspended_on_next_archive_processing(self):
        """AC9: user manually unsuspends a card, but the next archive
        processing re-suspends it (the add-on enforces archive state)."""
        col = self._make_col_with_notes(["w1"])
        payload = {
            "sets": [],
            "words": [{"id": "w1", "setId": None, "archivedAt": 1234}],
            "tombstones": [],
            "total": 1,
        }
        # First pass: suspend
        sync.apply_archive_signal(col, payload)
        note = col.notes[0]
        for card in note.cards():
            self.assertTrue(card.suspended)
        # User manually unsuspends
        for card in note.cards():
            card.suspended = False
        # Second pass: re-suspend (enforcing archive state)
        sync.apply_archive_signal(col, payload)
        for card in note.cards():
            self.assertTrue(card.suspended)


# anki-archive-sync (plan task 5): unsuspend_restored()
class UnsuspendRestoredTests(unittest.TestCase):
    def _make_col_with_suspended_note(self, entry_id="w1"):
        """Creates a note with ga_<id> tag, ga_arch_suspended tag, and
        suspended cards — simulating a note suspended by a previous sync."""
        col = FakeCollection()
        model = col.models.new("genau.academy")
        for name in ["Word", "Translation", "SentenceTarget", "SentenceTrans", "Audio"]:
            col.models.add_field(model, col.models.new_field(name))
        for tmpl in [{"Name": "t1", "Front": "f", "Back": "b"}]:
            t = col.models.new_template(tmpl["Name"])
            t["qfmt"] = tmpl["Front"]
            t["afmt"] = tmpl["Back"]
            col.models.add_template(model, t)
        col.models.add_dict(model)
        note = col.new_note(model)
        note.tags = ["ga_%s" % entry_id, "ga_arch_suspended"]
        col.add_note(note, 1)
        for card in note.cards():
            card.suspended = True
        return col, note

    def test_restored_entry_unsuspended_and_tag_removed(self):
        col, note = self._make_col_with_suspended_note("w1")
        payload = {"sets": [], "words": [], "tombstones": [], "total": 0}
        count = sync.unsuspend_restored(col, payload)
        self.assertEqual(count, 1)
        for card in note.cards():
            self.assertFalse(card.suspended)
        self.assertNotIn("ga_arch_suspended", note.tags)
        self.assertIn("ga_w1", note.tags)  # ga_<id> tag preserved

    def test_still_archived_stays_suspended(self):
        col, note = self._make_col_with_suspended_note("w1")
        payload = {
            "sets": [],
            "words": [{"id": "w1", "setId": None, "archivedAt": 1234}],
            "tombstones": [],
            "total": 1,
        }
        count = sync.unsuspend_restored(col, payload)
        self.assertEqual(count, 0)
        for card in note.cards():
            self.assertTrue(card.suspended)
        self.assertIn("ga_arch_suspended", note.tags)

    def test_global_tombstone_entry_not_unsuspended(self):
        """An entry in a global tombstone should not be unsuspended —
        it will be deleted by apply_archive_signal()."""
        col, note = self._make_col_with_suspended_note("w1")
        payload = {
            "sets": [],
            "words": [],
            "tombstones": [{"entryId": "w1", "scope": "global", "deletedAt": 1234}],
            "total": 1,
        }
        count = sync.unsuspend_restored(col, payload)
        self.assertEqual(count, 0)
        for card in note.cards():
            self.assertTrue(card.suspended)
        self.assertIn("ga_arch_suspended", note.tags)

    def test_note_without_ga_tag_skipped(self):
        """A note with ga_arch_suspended but no ga_<id> tag cannot be
        cross-referenced — skip it."""
        col, note = self._make_col_with_suspended_note("w1")
        note.tags = ["ga_arch_suspended"]  # remove ga_<id> tag
        payload = {"sets": [], "words": [], "tombstones": [], "total": 0}
        count = sync.unsuspend_restored(col, payload)
        self.assertEqual(count, 0)
        for card in note.cards():
            self.assertTrue(card.suspended)
        self.assertIn("ga_arch_suspended", note.tags)

    def test_multiple_notes_mixed_states(self):
        col, note1 = self._make_col_with_suspended_note("w1")
        # Add a second suspended note for w2
        model = col.models.by_name("genau.academy")
        note2 = col.new_note(model)
        note2.tags = ["ga_w2", "ga_arch_suspended"]
        col.add_note(note2, 1)
        for card in note2.cards():
            card.suspended = True
        # w1 restored (not in archived list), w2 still archived
        payload = {
            "sets": [],
            "words": [{"id": "w2", "setId": None, "archivedAt": 1234}],
            "tombstones": [],
            "total": 1,
        }
        count = sync.unsuspend_restored(col, payload)
        self.assertEqual(count, 1)
        # w1 unsuspended
        for card in note1.cards():
            self.assertFalse(card.suspended)
        self.assertNotIn("ga_arch_suspended", note1.tags)
        # w2 still suspended
        for card in note2.cards():
            self.assertTrue(card.suspended)
        self.assertIn("ga_arch_suspended", note2.tags)


# anki-archive-sync (plan task 6): sync_all() archive phase integration
class SyncAllArchiveTests(unittest.TestCase):
    def test_archived_404_skips_archive_phase(self):
        """Old server without the archived endpoint: sync completes,
        archive key is all zeros, existing behavior preserved."""
        routes = _standard_routes()  # archived defaults to 404
        opener, calls = _router(routes)
        col = FakeCollection()
        result = sync.sync_all(col, "https://app.example.com", "t", opener=opener)
        self.assertEqual(result["failures"], [])
        self.assertIn("archive", result)
        self.assertEqual(result["archive"], {"suspended": 0, "unsuspended": 0, "deleted": 0, "skipped": 0, "archived_notes": 0})
        # existing behavior: notes were created
        self.assertEqual(len(col.notes), 2)

    def test_archived_words_suspend_cards(self):
        """Archived endpoint returns a word: its cards are suspended,
        counts appear in the result."""
        # First, sync normally to create the notes
        routes = _standard_routes()
        opener, calls = _router(routes)
        col = FakeCollection()
        sync.sync_all(col, "https://app.example.com", "t", opener=opener)
        self.assertEqual(len(col.notes), 2)

        # Now sync with an archived endpoint that archives g1
        archived_payload = {
            "sets": [],
            "words": [{"id": "g1", "setId": None, "archivedAt": 1234}],
            "tombstones": [],
            "total": 1,
        }
        routes2 = _standard_routes(archived=archived_payload)
        opener2, calls2 = _router(routes2)
        result = sync.sync_all(col, "https://app.example.com", "t", opener=opener2)
        self.assertEqual(result["archive"]["suspended"], 1)
        self.assertEqual(result["archive"]["deleted"], 0)
        self.assertEqual(result["archive"]["unsuspended"], 0)
        self.assertEqual(result["archive"]["archived_notes"], 1)
        # g1's cards are suspended
        g1_note = next(n for n in col.notes if "ga_g1" in n.tags)
        for card in g1_note.cards():
            self.assertTrue(card.suspended)
        self.assertIn("ga_arch_suspended", g1_note.tags)

    def test_archived_global_tombstone_deletes_note(self):
        """Archived endpoint returns a global tombstone: the note is
        deleted, counts appear in the result."""
        routes = _standard_routes()
        opener, calls = _router(routes)
        col = FakeCollection()
        sync.sync_all(col, "https://app.example.com", "t", opener=opener)
        self.assertEqual(len(col.notes), 2)

        archived_payload = {
            "sets": [],
            "words": [],
            "tombstones": [{"entryId": "g1", "scope": "global", "deletedAt": 1234}],
            "total": 1,
        }
        routes2 = _standard_routes(archived=archived_payload)
        opener2, calls2 = _router(routes2)
        result = sync.sync_all(col, "https://app.example.com", "t", opener=opener2)
        self.assertEqual(result["archive"]["deleted"], 1)
        self.assertEqual(result["archive"]["suspended"], 0)
        self.assertEqual(result["archive"]["archived_notes"], 0)
        self.assertEqual(len(col.notes), 1)  # g1 deleted, g2 remains

    def test_restored_entry_unsuspended(self):
        """A note suspended by a previous sync, now restored: unsuspended
        on the next sync."""
        # First sync with an archived endpoint that suspends g1
        archived_payload = {
            "sets": [],
            "words": [{"id": "g1", "setId": None, "archivedAt": 1234}],
            "tombstones": [],
            "total": 1,
        }
        routes1 = _standard_routes(archived=archived_payload)
        opener1, calls1 = _router(routes1)
        col = FakeCollection()
        sync.sync_all(col, "https://app.example.com", "t", opener=opener1)
        g1_note = next(n for n in col.notes if "ga_g1" in n.tags)
        for card in g1_note.cards():
            self.assertTrue(card.suspended)

        # Second sync: g1 restored (archived endpoint returns empty)
        routes2 = _standard_routes(archived={"sets": [], "words": [], "tombstones": [], "total": 0})
        opener2, calls2 = _router(routes2)
        result = sync.sync_all(col, "https://app.example.com", "t", opener=opener2)
        self.assertEqual(result["archive"]["unsuspended"], 1)
        for card in g1_note.cards():
            self.assertFalse(card.suspended)
        self.assertNotIn("ga_arch_suspended", g1_note.tags)

    def test_archive_phase_error_does_not_abort_sync(self):
        """If the archived endpoint returns a 500, the sync continues
        (failure logged, not fatal)."""
        routes = _standard_routes()
        # Replace the archived route with a 500 error
        routes = [(k, h) for k, h in routes if k != "/api/anki-sync/archived"]
        routes.append(("/api/anki-sync/archived", _http_error(500)))
        opener, calls = _router(routes)
        col = FakeCollection()
        result = sync.sync_all(col, "https://app.example.com", "t", opener=opener)
        # Sync should still complete (notes created)
        self.assertEqual(len(col.notes), 2)
        # The archive failure should be logged
        self.assertTrue(any(f["deck"] == "Archive" for f in result["failures"]))
        # archive counts are all zero
        self.assertEqual(result["archive"], {"suspended": 0, "unsuspended": 0, "deleted": 0, "skipped": 0, "archived_notes": 0})

    def test_ac1a_fields_not_updated_while_archived(self):
        """AC1a: re-sync while entry remains archived; note fields are
        unchanged. The server filters archived entries from the glossary
        pull, so the note is not in the pull payload and its fields are
        not updated."""
        # First sync: both entries active, nothing archived
        routes1 = _standard_routes(archived={"sets": [], "words": [], "tombstones": [], "total": 0})
        opener1, _ = _router(routes1)
        col = FakeCollection()
        sync.sync_all(col, "https://app.example.com", "t", opener=opener1)
        self.assertEqual(len(col.notes), 2)
        g1 = next(n for n in col.notes if "ga_g1" in n.tags)
        original_fields = dict(zip(sync.FIELD_NAMES, g1.fields))
        original_word = original_fields["Word"]
        original_translation = original_fields["Translation"]

        # Second sync: g1 is archived on the server. The glossary pull
        # filters g1 out (server-side), archived endpoint shows it.
        # We simulate this by returning a glossary with only g2.
        archived_payload = {
            "sets": [],
            "words": [{"id": "g1", "setId": None, "archivedAt": 1234}],
            "tombstones": [],
            "total": 1,
        }
        # Custom routes: glossary returns only g2 (g1 filtered server-side)
        routes2 = [
            ("/api/anki-sync/sets", _ok({"sets": []})),
            ("/api/anki-sync/glossary", _ok(_page(GLOBAL_DECK, [_entry("g2", "das Brot", "bread")]))),
            ("/api/anki-sync/archived", _ok(archived_payload)),
        ]
        opener2, _ = _router(routes2)
        sync.sync_all(col, "https://app.example.com", "t", opener=opener2)

        # g1's cards are suspended
        for card in g1.cards():
            self.assertTrue(card.suspended)
        # g1's fields are UNCHANGED (not in the pull payload)
        current_fields = dict(zip(sync.FIELD_NAMES, g1.fields))
        self.assertEqual(current_fields["Word"], original_word)
        self.assertEqual(current_fields["Translation"], original_translation)

    def test_ac10_restore_unsuspend_then_field_updates_propagate(self):
        """AC10: restore the entry, unsuspend it, then process an active
        payload with updated fields and assert those updates propagate."""
        # First sync: g1 active, fields A
        routes1 = _standard_routes(archived={"sets": [], "words": [], "tombstones": [], "total": 0})
        opener1, _ = _router(routes1)
        col = FakeCollection()
        sync.sync_all(col, "https://app.example.com", "t", opener=opener1)
        g1 = next(n for n in col.notes if "ga_g1" in n.tags)
        initial_fields = dict(zip(sync.FIELD_NAMES, g1.fields))
        self.assertEqual(initial_fields["Word"], "der Arzt")

        # Second sync: g1 archived → cards suspended
        archived_payload = {
            "sets": [],
            "words": [{"id": "g1", "setId": None, "archivedAt": 1234}],
            "tombstones": [],
            "total": 1,
        }
        routes2 = _standard_routes(archived=archived_payload)
        opener2, _ = _router(routes2)
        sync.sync_all(col, "https://app.example.com", "t", opener=opener2)
        for card in g1.cards():
            self.assertTrue(card.suspended)

        # Third sync: g1 restored (archived endpoint empty), glossary
        # returns g1 with UPDATED fields
        routes3 = [
            ("/api/anki-sync/sets", _ok({"sets": []})),
            ("/api/anki-sync/glossary", _ok(_page(GLOBAL_DECK, [
                _entry("g1", "der Hausarzt", "family doctor"),
                _entry("g2", "das Brot", "bread"),
            ]))),
            ("/api/anki-sync/archived", _ok({"sets": [], "words": [], "tombstones": [], "total": 0})),
        ]
        opener3, _ = _router(routes3)
        result = sync.sync_all(col, "https://app.example.com", "t", opener=opener3)

        # g1 unsuspended (restored)
        for card in g1.cards():
            self.assertFalse(card.suspended)
        self.assertNotIn("ga_arch_suspended", g1.tags)
        # g1's fields UPDATED (entry is active again, in the pull payload)
        updated_fields = dict(zip(sync.FIELD_NAMES, g1.fields))
        self.assertEqual(updated_fields["Word"], "der Hausarzt")
        self.assertEqual(updated_fields["Translation"], "family doctor")
        self.assertEqual(result["archive"]["unsuspended"], 1)

    def test_archive_progress_completion_follows_local_processing(self):
        archived_payload = {
            "sets": [],
            "words": [{"id": "g1", "setId": None, "archivedAt": 1234}],
            "tombstones": [{"entryId": "g2", "scope": "global", "deletedAt": 1234}],
            "total": 1,
        }
        opener, _ = _router(_standard_routes(archived=archived_payload))
        col = FakeCollection()
        events = []

        def on_progress(done, total, label):
            if label != sync.PHASE_ARCHIVE:
                return
            g1 = next((n for n in col.notes if "ga_g1" in n.tags), None)
            g2_present = any("ga_g2" in n.tags for n in col.notes)
            g1_suspended = bool(g1 and any(card.suspended for card in g1.cards()))
            events.append((done, total, g1_suspended, g2_present))

        result = sync.sync_all(
            col, "https://app.example.com", "t", opener=opener,
            on_progress=on_progress,
        )
        self.assertEqual([(event[0], event[1]) for event in events], [(1, 2), (2, 2)])
        self.assertFalse(events[0][2])
        self.assertTrue(events[0][3])
        self.assertTrue(events[1][2])
        self.assertFalse(events[1][3])
        self.assertEqual(result["archive"]["suspended"], 1)
        self.assertEqual(result["archive"]["deleted"], 1)

    def test_archive_progress_tombstone_only_completion(self):
        archived_payload = {
            "sets": [], "words": [],
            "tombstones": [{"entryId": "g1", "scope": "global", "deletedAt": 1234}],
            "total": 0,
        }
        opener, _ = _router(_standard_routes(archived=archived_payload))
        events = []
        result = sync.sync_all(
            FakeCollection(), "https://app.example.com", "t", opener=opener,
            on_progress=lambda done, total, label: events.append((done, total))
            if label == sync.PHASE_ARCHIVE else None,
        )
        self.assertEqual(events, [(0, 1), (1, 1)])
        self.assertEqual(result["archive"]["deleted"], 1)

    def test_archive_progress_empty_and_404_emit_nothing(self):
        for archived in [
            {"sets": [], "words": [], "tombstones": [], "total": 0},
            None,
        ]:
            with self.subTest(archived=archived):
                opener, _ = _router(_standard_routes(archived=archived))
                events = []
                sync.sync_all(
                    FakeCollection(), "https://app.example.com", "t", opener=opener,
                    on_progress=lambda done, total, label: events.append((done, total))
                    if label == sync.PHASE_ARCHIVE else None,
                )
                self.assertEqual(events, [])

    def test_archive_progress_partial_payload_is_not_forced_complete(self):
        page1 = {
            "sets": [], "words": [{"id": "g1", "setId": None, "archivedAt": 1234}],
            "tombstones": [], "total": 3,
        }
        page2 = {"sets": [], "words": [], "tombstones": [], "total": 3}

        def archived_handler(req):
            payload = page1 if "offset=0" in req.full_url else page2
            return FakeRes(json.dumps(payload).encode())

        routes = [
            (key, archived_handler if key == "/api/anki-sync/archived" else handler)
            for key, handler in _standard_routes()
        ]
        opener, _ = _router(routes)
        events = []
        result = sync.sync_all(
            FakeCollection(), "https://app.example.com", "t", opener=opener,
            on_progress=lambda done, total, label: events.append((done, total))
            if label == sync.PHASE_ARCHIVE else None,
        )
        self.assertEqual(events, [(1, 3), (1, 3)])
        self.assertEqual(result["archive"]["suspended"], 1)


# anki-archive-sync (plan task 7): result_message() archive counts display
class ResultMessageArchiveTests(unittest.TestCase):
    def _make_result(self, archive=None):
        return {
            "decks": [{
                "deck": GLOBAL_DECK,
                "total": 2,
                "added": 2,
                "updated": 0,
                "already_present": 0,
                "skipped_audio": 0,
                "skipped_invalid": 0,
            }],
            "failures": [],
            "archive": archive or {"suspended": 0, "unsuspended": 0, "deleted": 0, "skipped": 0},
        }

    def test_no_archive_counts_no_archive_section(self):
        result = self._make_result()
        msg = sync.result_message(result)
        self.assertNotIn("Archive:", msg)

    def test_missing_archive_key_no_error(self):
        """Old result format without the archive key should not error."""
        result = {
            "decks": [{
                "deck": GLOBAL_DECK,
                "total": 2,
                "added": 2,
                "updated": 0,
                "already_present": 0,
                "skipped_audio": 0,
                "skipped_invalid": 0,
            }],
            "failures": [],
        }
        msg = sync.result_message(result)
        self.assertNotIn("Archive:", msg)
        self.assertIn("Sync complete", msg)

    def test_suspended_count_shows_archive_section(self):
        result = self._make_result({"suspended": 3, "unsuspended": 0, "deleted": 0, "skipped": 0})
        msg = sync.result_message(result)
        self.assertIn("Archive:", msg)
        self.assertIn("3 suspended", msg)
        # Only "suspended" should appear in the Archive section
        archive_section = msg.split("Archive:")[1]
        self.assertNotIn("unsuspended", archive_section)
        self.assertNotIn("deleted", archive_section)

    def test_unsuspended_count_shows_archive_section(self):
        result = self._make_result({"suspended": 0, "unsuspended": 2, "deleted": 0, "skipped": 0})
        msg = sync.result_message(result)
        self.assertIn("Archive:", msg)
        self.assertIn("2 unsuspended", msg)

    def test_deleted_count_shows_archive_section(self):
        result = self._make_result({"suspended": 0, "unsuspended": 0, "deleted": 1, "skipped": 0})
        msg = sync.result_message(result)
        self.assertIn("Archive:", msg)
        self.assertIn("1 deleted", msg)

    def test_zero_archived_notes_omits_label(self):
        result = self._make_result({
            "suspended": 0, "unsuspended": 0, "deleted": 0,
            "skipped": 0, "archived_notes": 0,
        })
        msg = sync.result_message(result)
        self.assertNotIn("notes archived", msg)

    def test_old_result_without_archived_notes_is_compatible(self):
        result = self._make_result({"suspended": 1, "unsuspended": 0, "deleted": 0, "skipped": 0})
        msg = sync.result_message(result)
        self.assertIn("1 suspended", msg)
        self.assertNotIn("notes archived", msg)

    def test_existing_archive_labels_remain(self):
        result = self._make_result({
            "suspended": 3, "unsuspended": 2, "deleted": 1,
            "skipped": 0, "archived_notes": 4,
        })
        msg = sync.result_message(result)
        self.assertIn("3 suspended", msg)
        self.assertIn("2 unsuspended", msg)
        self.assertIn("1 deleted", msg)
        self.assertIn("4 notes archived", msg)

    def test_multiple_counts_all_shown(self):
        result = self._make_result({"suspended": 3, "unsuspended": 2, "deleted": 1, "skipped": 0})
        msg = sync.result_message(result)
        self.assertIn("Archive:", msg)
        self.assertIn("3 suspended", msg)
        self.assertIn("2 unsuspended", msg)
        self.assertIn("1 deleted", msg)
