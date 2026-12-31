"""genau.academy Sync — the sync core (anki-addon-sync).

Pulls the user's global glossary from the app server over HTTPS with a bearer
token (GET /api/anki-sync/glossary) and writes the notes into the collection
natively via mw.col — no AnkiConnect, no direct SQLite access.

Note-shape parity with the app's .apkg export (src/lib/ankiExport.ts) is the
point of this module: model "genau.academy", the dated deck returned by
the server, the five fields (Word/Translation/SentenceTarget/SentenceTrans/
Audio), content-based guids, `ga_<id>` tags — so add-on syncs and .apkg
imports dedup against each other. Nothing is ever deleted from Anki.

target-language-beta: the word fields are language-neutral (Word /
SentenceTarget, renamed from German / SentenceDe). Existing notetypes are
renamed IN PLACE (same field ords, same templates, same guids and model id),
so old notes keep their content and keep deduping against new syncs; the
pull payload accepts both the canonical keys (word / sentenceTarget) and the
legacy aliases (german / sentenceDe) from older servers.

anki-audio-speed: the sync options dialog (dialog.py) passes per-sync options
through pull()/pull_all()/sync_all()/sync_collection(): `speed` (None = the
server's profile pace) is sent as ?speed=, `force` as ?force=1 (regenerate all
audio — the server then bypasses its TTS cache), and `regenerate_audio=False`
makes already-present notes keep their existing Audio field and media file
while notes new to Anki still get audio. fetch_preview() backs the dialog's
"Play sample" button.

This module is importable without Anki (the tests run against a fake
collection); only __init__.py touches aqt/mw.
"""

import base64
import hashlib
import html
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request

# --- note shape, ported verbatim from src/lib/ankiExport.ts ---

MODEL_ID = 1700000000001
MODEL_NAME = "genau.academy"
FIELD_NAMES = ["Word", "Translation", "SentenceTarget", "SentenceTrans", "Audio"]

# target-language-beta: in-place renames of the pre-rename note shape.
# Field ords, templates, guids and MODEL_ID are unchanged — only the names.
FIELD_RENAMES = {"German": "Word", "SentenceDe": "SentenceTarget"}
TEMPLATE_RENAMES = {"Translation → DE": "Translation → Target", "DE → Translation": "Target → Translation"}

# escapeField: Anki field separator, HTML, [sound: tags and newlines.
# owasp-audit L2: Anki renders fields as HTML in a JS-capable webview and plays
# any [sound:...] tag in a field, so text fields are HTML-escaped (& < > " ')
# and "[sound:" is defused before \n -> <br>. The Audio field is built
# separately from the add-on-chosen file name and keeps its live [sound:...].
# Byte-for-byte the same as the server's escapeField (src/lib/ankiExport.ts).
_SOUND_TAG_RE = re.compile(r"\[(sound):", re.IGNORECASE)


def escape_field(s):
    s = (s or "").replace("\x1f", " ")
    s = html.escape(s, quote=True)
    s = _SOUND_TAG_RE.sub(r"[\1&#58;", s)
    return s.replace("\n", "<br>")


# noteGuid: content-based and stable across syncs/exports for the same word.
# anki-addon-sync-sets: set pulls scope the guid as "ga-set:<set id>" — the
# same scope the server's per-set .apkg export uses — so a word generated for
# a set (its own sample sentence) is a distinct note from the same word in
# the global glossary. The no-param global pull keeps the legacy word-only
# scope, byte-for-byte.
def note_guid(word, set_id=None):
    scope = "ga-glossary" if set_id is None else "ga-set:" + set_id
    payload = json.dumps([scope, MODEL_ID, word], separators=(",", ":"))
    return "ga-" + hashlib.sha1(payload.encode("utf-8")).hexdigest()


MODEL_CSS = (
    ".card {\n font-family: arial;\n font-size: 20px;\n text-align: center;\n"
    " color: black;\n background-color: white;\n}\n"
)

# The card templates, identical to the .apkg export's (anki-card-front-context):
# each direction carries its own language's sentence on the FRONT, so the
# example is visible with the question; the audio (the target sentence's)
# plays only on the BACK (answer side) of both cards.
CARD_TEMPLATES = [
    {
        "Name": "Translation → Target",
        "Front": "{{Translation}}<br><em>{{SentenceTrans}}</em>",
        "Back": "{{FrontSide}}<hr id=\"answer\">{{Word}}<br><em>{{SentenceTarget}}</em>{{Audio}}",
    },
    {
        "Name": "Target → Translation",
        "Front": "{{Word}}<br><em>{{SentenceTarget}}</em>",
        "Back": "{{FrontSide}}<hr id=\"answer\">{{Translation}}<br><em>{{SentenceTrans}}</em>{{Audio}}",
    },
]


class SyncError(Exception):
    """Any sync failure the UI shows as a message."""


class TokenInvalidError(SyncError):
    """401 from the server — the token is missing, unknown or revoked."""


class TokenExpiredError(SyncError):
    """Server reports the token has expired — distinct from invalid/revoked."""


class AddonOutdatedError(SyncError):
    """426 / ANKI_SYNC_ADDON_OUTDATED — the server syncs only the latest
    add-on version and this one is older (or sent no version at all)."""


class InsecureURLError(SyncError):
    """serverUrl is not HTTPS (and not a DEV-mode localhost exception)."""


# --- security hardening (2026-12-27 security map findings F-1/F-2/F-3) ---

# Entry IDs from the server are used in media filenames ("ga_<id>.mp3"),
# [sound:...] tags, and Anki search queries ("tag:ga_<id>"). A compromised
# server could send an id containing path separators or HTML — so the id is
# validated against a strict allowlist before any use. Ids that fail
# validation are rejected (the entry is skipped, not sanitized silently).
_ENTRY_ID_RE = re.compile(r"^[a-zA-Z0-9_-]+$")


def sanitize_entry_id(entry_id):
    """Validate a server-provided entry id against a strict allowlist.

    Returns the id unchanged when it matches ^[a-zA-Z0-9_-]+$ (the expected
    shape of glossary entry ids). Raises SyncError otherwise — the caller
    skips the entry rather than risking path traversal (F-1) or [sound: tag
    breakout (F-2) from a malicious/compromised server.
    """
    if not entry_id or not isinstance(entry_id, str):
        raise SyncError("Server sent an entry with a missing or non-string id.")
    if not _ENTRY_ID_RE.match(entry_id):
        raise SyncError(
            "Server sent an entry with an invalid id (only letters, digits, "
            "hyphens and underscores are allowed). Skipping this entry."
        )
    return entry_id


# Dev-mode localhost hosts allowed to use plain http:// (everything else
# must be https://). The devMode config flag gates this exception.
_DEV_LOCALHOST_HOSTS = {"localhost", "127.0.0.1", "[::1]"}


def validate_server_url(server_url, dev_mode=False):
    """Enforce HTTPS on the server URL (security map open question #1).

    Production must use https:// — the bearer token is sent on every request
    and must never travel in cleartext. The only exception is DEV mode
    (config.json "devMode": true) combined with a localhost host, for local
    development against a locally-running server.

    Raises InsecureURLError when the URL fails validation. Returns the
    normalized URL (trailing slash stripped) on success.
    """
    if not server_url:
        raise InsecureURLError("Server URL is not configured.")
    url = server_url.strip().rstrip("/")
    lower = url.lower()
    if lower.startswith("https://"):
        return url
    if lower.startswith("http://"):
        host = urllib.parse.urlparse(url).hostname or ""
        if dev_mode and host in _DEV_LOCALHOST_HOSTS:
            return url
        if dev_mode:
            raise InsecureURLError(
                "DEV mode only allows http:// for localhost — got http://%s. "
                "Use https:// for any non-local server." % host
            )
        raise InsecureURLError(
            "Server URL must use https:// (got http://). The bearer token is "
            "sent on every request and must not travel in cleartext. For local "
            'development, set "devMode": true in the add-on config and use a '
            "localhost URL."
        )
    raise InsecureURLError(
        "Server URL must start with https:// (got %r)." % server_url
    )


# Fallback text when the server answers 426 without a parseable {error} body.
ADDON_OUTDATED_MESSAGE = (
    "This add-on version is outdated — the server only syncs the latest version. "
    "Update the add-on (in the app: Settings → Anki Sync → Download the add-on), "
    "restart Anki, then sync again."
)


def _read_error_body(e):
    """Parse the {error:{code,message}} body of an HTTPError response.

    Returns (code, message) — both None when the body is missing/unparseable.
    The message is HTML-escaped (F-3): it is shown in Anki's JS-capable
    webview via showWarning/showInfo.
    """
    code = None
    message = None
    try:
        raw = e.read()
        if raw:
            err = (json.loads(raw.decode("utf-8")) or {}).get("error") or {}
            code = err.get("code")
            raw_message = err.get("message")
            message = html.escape(raw_message, quote=True) if raw_message else None
    except Exception:
        pass
    return code, message


def _raise_for_401(e):
    """Raise the right error for a 401 — distinguishing expired from invalid.

    The server returns {"error":{"code":"ANKI_SYNC_TOKEN_EXPIRED"}} when the
    token has passed its expiry date, vs the generic invalid/revoked case.
    """
    code, message = _read_error_body(e)
    if code == "ANKI_SYNC_TOKEN_EXPIRED":
        raise TokenExpiredError(
            message or "Your token has expired — generate a new one in Settings → Anki Sync."
        ) from e
    raise TokenInvalidError(
        "Token invalid or revoked — generate a new one in Settings."
    ) from e


def _http_sync_error(e):
    """Map an HTTPError to the right SyncError. When the server's {error} body
    names ANKI_SYNC_ADDON_OUTDATED (or the status is 426 Upgrade Required) the
    pull was refused because this add-on is not the latest — return an
    AddonOutdatedError carrying the server's message (or the built-in one) so
    the UI says exactly what to do. Anything else stays the plain
    "HTTP <code>" error that older add-ons show for every failure."""
    code, message = _read_error_body(e)
    if code == "ANKI_SYNC_ADDON_OUTDATED" or e.code == 426:
        return AddonOutdatedError(message or ADDON_OUTDATED_MESSAGE)
    if code == "ANKI_SYNC_TOKEN_EXPIRED":
        return TokenExpiredError(
            message or "Your token has expired — generate a new one in Settings."
        )
    return SyncError("The server answered HTTP %s. Check the server URL." % e.code)


# Anki loads add-ons once at startup, so installing/updating this add-on
# always needs a restart — shown on the sync result screen.
RESTART_NOTE = (
    "Note: after installing or updating this add-on, restart Anki once to activate it."
)


def short_deck_name(deck_name):
    """Strip the 'genau.academy::<Lang>::' prefix — show only the set/date name.

    Deck names come from the server as 'genau.academy::German::przymiotniki
    pozytywne' or 'genau.academy::German::2026-12-27'. The full path is
    noise in progress labels and result dialogs; the last component is what
    the user recognises.
    """
    if not deck_name:
        return deck_name
    parts = deck_name.split("::")
    return parts[-1] if parts else deck_name


def _deck_result_line(d):
    """One line of the result list for a single deck — only what's notable.

    Always: short deck name + total word count. Then only the extras that
    are non-zero: new words, without audio, skipped (invalid id). Updated /
    already-present counts are the default case and stay hidden to keep the
    list scannable.
    """
    name = short_deck_name(d["deck"])
    parts = ["%d words" % d["total"]]
    if d["added"]:
        parts.append("%d new" % d["added"])
    if d["skipped_audio"]:
        parts.append("%d without audio" % d["skipped_audio"])
    if d.get("skipped_invalid"):
        parts.append("%d skipped (invalid id)" % d["skipped_invalid"])
    return "<li><b>%s</b> — %s</li>" % (html.escape(name), " — ".join(parts))


def result_message(result, speed=None):
    """The English text of the sync result dialog (counts + restart note).

    anki-sync-result-ui: deck names are shortened (no 'genau.academy::
    <Lang>::' prefix) and the multi-deck case renders as an HTML <ul> so
    Anki's showInfo shows a scannable bulleted list. Each line shows the
    total word count plus only the notable diffs (new words, missing audio)
    and any errors — the verbose '0 added, N updated, 0 already in Anki'
    breakdown is gone.

    Accepts the sync_all result {"decks": [...], "failures": [...]}; a bare
    single-deck sync_collection result (no "decks" key) is still accepted.
    `speed` (anki-audio-speed): when the sync ran with an overwritten speech
    speed, one extra line notes the effective speed; None keeps the 1.x text.
    """
    speed_note = "Audio for this sync was created at %g×.<br><br>" % speed if speed is not None else ""
    if "decks" in result:
        decks = result["decks"]
        failures = result.get("failures") or []
    else:
        decks = [result]
        failures = []
    # anki-archive-sync (ADR-3): show archive counts only when non-zero.
    # Use .get() for archived_notes so older result objects remain compatible.
    archive = result.get("archive") or {}
    archive_parts = []
    if archive.get("suspended"):
        archive_parts.append("%d suspended" % archive["suspended"])
    if archive.get("unsuspended"):
        archive_parts.append("%d unsuspended" % archive["unsuspended"])
    if archive.get("deleted"):
        archive_parts.append("%d deleted" % archive["deleted"])
    if archive.get("archived_notes"):
        archive_parts.append("%d notes archived" % archive["archived_notes"])
    archive_note = ""
    if archive_parts:
        archive_note = "<b>Archive:</b> " + ", ".join(archive_parts)
    if not failures and all(d["total"] == 0 for d in decks):
        empty_message = "Nothing to sync — your glossary is empty.<br><br>"
        if archive_note:
            empty_message += archive_note + "<br><br>"
        return empty_message + RESTART_NOTE

    items = []
    for d in decks:
        if d["total"] == 0:
            items.append("<li><b>%s</b> — no words</li>" % html.escape(short_deck_name(d["deck"])))
        else:
            items.append(_deck_result_line(d))
    for f in failures:
        items.append(
            '<li><b>%s</b> — <span style="color:#cc0000;">%s</span></li>'
            % (html.escape(short_deck_name(f["deck"])), html.escape(f["error"]))
        )

    footer = "Re-syncs update the same cards; nothing is ever deleted from Anki."
    # notes-first-audio (AC9): a sync interrupted in the audio phase has all its
    # notes already; say so, and that running the sync again fetches just the
    # missing audio — the reassuring half of "audio may still be generating".
    if sum(int(d.get("skipped_audio") or 0) for d in decks):
        footer += "<br><br>Some audio is still missing — re-run the sync any time; it only fetches what is missing."
    if len(decks) == 1 and not failures:
        # Single deck: header carries the deck name, body is just the counts.
        d = decks[0]
        header = "Sync complete — <b>%s</b>" % html.escape(short_deck_name(d["deck"]))
        parts = ["%d words" % d["total"]]
        if d["added"]:
            parts.append("%d new" % d["added"])
        if d["skipped_audio"]:
            parts.append("%d without audio" % d["skipped_audio"])
        if d.get("skipped_invalid"):
            parts.append("%d skipped (invalid id)" % d["skipped_invalid"])
        body = " — ".join(parts)
    else:
        header = "Sync complete."
        body = "<ul>%s</ul>" % "".join(items)

    return "%s<br><br>%s<br><br>%s<br><br>%s%s%s" % (header, body, footer, archive_note, speed_note, RESTART_NOTE)


# --- the pull ---

# Page size for the paged pull: each page triggers server-side TTS for its
# entries only, so the add-on can advance its progress bar per page.
PULL_PAGE_LIMIT = 50
# notes-first-audio: the text-only phase asks for bigger pages — the server's
# MAX_PAGE_LIMIT is 200 and a page carries no audio, so fewer round trips and
# no base64 in memory. The inline/fallback mode keeps the historical 50.
TEXT_PULL_PAGE_LIMIT = 200

# anki-audio-speed: the dialog's Slow / Normal / Fast choices, as speeds sent to
# the server (?speed=, validated 0.5-1.5 there — same values as the app's
# read-aloud speed pills).
SPEED_PRESETS = {"slow": 0.8, "normal": 1.0, "fast": 1.2}


def pull(server_url, token, timeout=120, opener=None, offset=None, limit=None, addon_version=None, set_id=None, speed=None, force=False, audio=True):
    """GET {serverUrl}/api/anki-sync/glossary with the bearer token.

    Returns the parsed payload { lang, speed, deck, total, entries }.
    `offset`/`limit` page the entries (the server synthesizes audio for the
    requested page only and always reports the full glossary size as `total`);
    without them the whole glossary comes in one response. `opener` is
    injectable for tests (defaults to urllib.request.urlopen).
    `addon_version` (when set) is sent as X-GA-Addon-Version so the server
    can record which version this device runs.
    `set_id` (anki-addon-sync-sets) scopes the pull to one personal set —
    `?set=<id>`, deck named after the set. Without it the request is exactly
    the 1.1.0 global pull.
    `speed`/`force` (anki-audio-speed): sent as `?speed=` / `?force=1` only when
    set — additive params, so requests without them are byte-identical to the
    pre-change pull and old servers ignore them.
    `audio=False` (notes-first-audio): sent as `?audio=0` — the server then
    returns the text with `audioBase64: null` and synthesizes nothing. A server
    that predates the param ignores it and still inlines audio (the caller
    detects that and keeps the single-phase behavior).
    """
    url = server_url.rstrip("/") + "/api/anki-sync/glossary"
    qs = []
    if set_id is not None:
        qs.append("set=" + urllib.parse.quote(set_id, safe=""))
    if offset is not None:
        qs.append("offset=%d" % offset)
    if limit is not None:
        qs.append("limit=%d" % limit)
    if speed is not None:
        qs.append("speed=%s" % urllib.parse.quote("%g" % speed, safe=""))
    if force:
        qs.append("force=1")
    if not audio:
        qs.append("audio=0")
    if qs:
        url += "?" + "&".join(qs)
    headers = {"Authorization": "Bearer " + token}
    if addon_version:
        headers["X-GA-Addon-Version"] = addon_version
    req = urllib.request.Request(url, headers=headers)
    open_fn = opener or urllib.request.urlopen
    try:
        with open_fn(req, timeout=timeout) as res:
            return json.loads(res.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code == 401:
            _raise_for_401(e)
        raise _http_sync_error(e) from e
    except urllib.error.URLError as e:
        raise SyncError("Could not reach the server: %s" % e.reason) from e


def pull_sets(server_url, token, timeout=120, opener=None, addon_version=None):
    """GET {serverUrl}/api/anki-sync/sets with the bearer token.

    anki-addon-sync-sets: the server's list of the user's sync-enabled
    personal sets, [{ id, name, deck, wordCount }]. Returns None on HTTP 404
    — a server without the endpoint (pre-1.2.0 server software) just means
    "no sets to sync", and the add-on falls back to the 1.1.0 global-only
    behavior without an error. 401 maps to TokenInvalidError like pull().
    """
    url = server_url.rstrip("/") + "/api/anki-sync/sets"
    headers = {"Authorization": "Bearer " + token}
    if addon_version:
        headers["X-GA-Addon-Version"] = addon_version
    req = urllib.request.Request(url, headers=headers)
    open_fn = opener or urllib.request.urlopen
    try:
        with open_fn(req, timeout=timeout) as res:
            payload = json.loads(res.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code == 401:
            _raise_for_401(e)
        if e.code == 404:
            return None
        raise SyncError("The server answered HTTP %s. Check the server URL." % e.code) from e
    except urllib.error.URLError as e:
        raise SyncError("Could not reach the server: %s" % e.reason) from e
    return payload.get("sets") or []


# anki-archive-sync: the archived endpoint. The server paginates the
# `words` list only; `sets` and `tombstones` are returned on the first
# page. See ADR-5 in docs/sdlc/2026-12-30-anki-archive-sync/research.md.


def pull_archived(server_url, token, timeout=120, opener=None, addon_version=None, set_id=None, offset=None, limit=None):
    """GET {serverUrl}/api/anki-sync/archived with the bearer token.

    Returns the parsed payload {sets, words, tombstones, total}.
    Returns None on HTTP 404 (server without the endpoint — the caller
    skips the archive phase). 401 maps to TokenInvalidError /
    TokenExpiredError like pull_sets(). Supports ?set=, ?offset=,
    ?limit= query params. No ?since= cursor (ADR-5: eager paging only).
    """
    url = server_url.rstrip("/") + "/api/anki-sync/archived"
    qs = []
    if set_id is not None:
        qs.append("set=" + urllib.parse.quote(set_id, safe=""))
    if offset is not None:
        qs.append("offset=%d" % offset)
    if limit is not None:
        qs.append("limit=%d" % limit)
    if qs:
        url += "?" + "&".join(qs)
    headers = {"Authorization": "Bearer " + token}
    if addon_version:
        headers["X-GA-Addon-Version"] = addon_version
    req = urllib.request.Request(url, headers=headers)
    open_fn = opener or urllib.request.urlopen
    try:
        with open_fn(req, timeout=timeout) as res:
            return json.loads(res.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code == 401:
            _raise_for_401(e)
        if e.code == 404:
            return None
        raise _http_sync_error(e) from e
    except urllib.error.URLError as e:
        raise SyncError("Could not reach the server: %s" % e.reason) from e


def _archive_total(payload):
    """Return the server word total plus first-page tombstones.

    The server total excludes tombstones. When it is absent, the payload's
    accumulated words are the available count; archive paging stops in that
    case, preserving the existing no-total behavior.
    """
    total = payload.get("total")
    if total is None:
        total = len(payload.get("words") or [])
    return total + len(payload.get("tombstones") or [])


def pull_archived_all(server_url, token, timeout=120, opener=None, addon_version=None, set_id=None, page_size=200, on_progress=None):
    """Fetch ALL pages of the archived endpoint. Returns the merged
    payload {sets, words, tombstones, total} or None on 404.

    ADR-5 paging semantics: the server paginates the `words` list only.
    `sets` and `tombstones` are taken from the FIRST page only —
    subsequent pages' arrays are ignored. Only `words` accumulates
    across pages. Stop when: len(accumulated_words) >= total, or a page
    returns no words, or total is None (no paging support).

    The optional `on_progress(done, total)` callback reports accumulated
    words against the combined word-and-tombstone total. It is not called
    for 404s, empty payloads, or later empty pages.
    """
    first = pull_archived(
        server_url, token, timeout=timeout, opener=opener,
        addon_version=addon_version, set_id=set_id, offset=0, limit=page_size,
    )
    if first is None:
        return None
    sets = first.get("sets") or []
    tombstones = first.get("tombstones") or []
    words = list(first.get("words") or [])
    total = first.get("total")
    if on_progress is not None and (words or tombstones):
        on_progress(len(words), _archive_total(first))
    if total is None or len(words) >= total or not (first.get("words") or []):
        return {"sets": sets, "words": words, "tombstones": tombstones, "total": total}
    while True:
        page = pull_archived(
            server_url, token, timeout=timeout, opener=opener,
            addon_version=addon_version, set_id=set_id,
            offset=len(words), limit=page_size,
        )
        if page is None:
            break  # 404 mid-pagination: return what we have
        page_words = page.get("words") or []
        if not page_words:
            break
        words.extend(page_words)
        if on_progress is not None:
            # Later pages may repeat tombstones; the first payload counts them once.
            on_progress(len(words), _archive_total(first))
        if total is not None and len(words) >= total:
            break
    return {"sets": sets, "words": words, "tombstones": tombstones, "total": total}


def pull_count(server_url, token, timeout=30, opener=None, addon_version=None, set_id=None):
    """GET {serverUrl}/api/anki-sync/glossary?count_only=1 — just the word count.

    anki-sync-tts-mistral: the add-on fetches counts upfront (global glossary
    + each set) so the progress dialog can be determinate (0-100%) from the
    first moment instead of starting indeterminate and never switching.
    Returns the total word count, or None on HTTP 404 (old server without
    count_only support — the caller falls back to per-deck progress).
    """
    url = server_url.rstrip("/") + "/api/anki-sync/glossary?count_only=1"
    if set_id is not None:
        url += "&set=" + urllib.parse.quote(set_id, safe="")
    headers = {"Authorization": "Bearer " + token}
    if addon_version:
        headers["X-GA-Addon-Version"] = addon_version
    req = urllib.request.Request(url, headers=headers)
    open_fn = opener or urllib.request.urlopen
    try:
        with open_fn(req, timeout=timeout) as res:
            payload = json.loads(res.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code == 401:
            _raise_for_401(e)
        if e.code == 404:
            return None
        raise SyncError("The server answered HTTP %s. Check the server URL." % e.code) from e
    except urllib.error.URLError as e:
        raise SyncError("Could not reach the server: %s" % e.reason) from e
    return payload.get("total")


def pull_all(server_url, token, limit=None, on_progress=None, timeout=120, opener=None, addon_version=None, set_id=None, speed=None, force=False, audio=True):
    """Pull the whole glossary page by page, calling on_progress(done, total)
    for every entry as it arrives (`total` is None until the first response
    reports it).

    Returns the merged payload { lang, speed, deck, total, entries } with ALL
    entries. Against a server without paging (no `total` in the response) the
    first response already is the whole glossary and is returned as-is.
    `addon_version` is forwarded to every page's pull (X-GA-Addon-Version).
    `speed`/`force` (anki-audio-speed) are forwarded to every page's pull.
    `audio=False` (notes-first-audio) asks every page for text only
    (`?audio=0`) and pages at TEXT_PULL_PAGE_LIMIT (200); an explicit `limit`
    always wins. `on_progress` fires per entry, so the progress bar advances
    while a big page downloads instead of jumping once per page.
    """
    if limit is None:
        limit = PULL_PAGE_LIMIT if audio else TEXT_PULL_PAGE_LIMIT
    entries = []
    first = None
    offset = 0
    while True:
        payload = pull(server_url, token, timeout=timeout, opener=opener, offset=offset, limit=limit, addon_version=addon_version, set_id=set_id, speed=speed, force=force, audio=audio)
        if first is None:
            first = payload
        page = payload.get("entries") or []
        total = payload.get("total") if "total" in payload else None
        # Per-entry progress: the notes-first phase writes one note per entry, so
        # the bar should move with the entries that actually arrived.
        for i in range(len(page)):
            if on_progress:
                on_progress(offset + i + 1, total)
        entries.extend(page)
        if total is None:
            # Pre-paging server: the single response is the complete glossary.
            if not page and on_progress:
                on_progress(0, 0)
            merged = dict(first)
            merged["entries"] = entries
            return merged
        if not page:
            if on_progress:
                on_progress(len(entries), total)
            merged = dict(first)
            merged["total"] = total
            merged["entries"] = entries
            return merged
        if len(page) < limit or len(entries) >= total:
            merged = dict(first)
            merged["total"] = total
            merged["entries"] = entries
            return merged
        offset += len(page)


def fetch_preview(server_url, token, speed, timeout=30, opener=None, addon_version=None):
    """GET {serverUrl}/api/anki-sync/preview?speed=<speed> with the bearer token.

    anki-audio-speed: the sync options dialog's "Play sample" button — one fixed
    sample sentence in the user's target language, synthesized at `speed`.
    Returns the raw audio bytes. 404 means the server predates previews (the
    dialog then disables the button); 401/426/network errors map exactly like
    pull().
    """
    url = server_url.rstrip("/") + "/api/anki-sync/preview?speed=" + urllib.parse.quote("%g" % speed, safe="")
    headers = {"Authorization": "Bearer " + token}
    if addon_version:
        headers["X-GA-Addon-Version"] = addon_version
    req = urllib.request.Request(url, headers=headers)
    open_fn = opener or urllib.request.urlopen
    try:
        with open_fn(req, timeout=timeout) as res:
            return res.read()
    except urllib.error.HTTPError as e:
        if e.code == 401:
            _raise_for_401(e)
        if e.code == 404:
            raise SyncError("This server does not offer audio preview.") from e
        raise _http_sync_error(e) from e
    except urllib.error.URLError as e:
        raise SyncError("Could not reach the server: %s" % e.reason) from e


# notes-first-audio: the audio endpoint takes at most this many ids per request
# (the server's own cap); the sync chunks its needed ids into batches of it.
AUDIO_BATCH = 200


def pull_audio(server_url, token, ids, timeout=120, opener=None, addon_version=None, set_id=None, speed=None, force=False):
    """POST {serverUrl}/api/anki-sync/audio with the bearer token.

    notes-first-audio: the second sync phase. The body carries entry **ids**
    only — `{"ids": [...], "set"?, "speed"?, "force"?}` — never sentence text:
    the server resolves the sentence from the user's own glossary. Ids are
    validated with `sanitize_entry_id` before they are sent (an invalid id never
    reaches the server), and the batch must hold 1..AUDIO_BATCH valid ids.

    Returns {entry_id: base64} for every response entry that carries audio (a
    null — synthesis failed, audio disabled, no sentence — is simply absent).
    Returns None on HTTP 404: a server without the endpoint, so the caller keeps
    the notes and reports the audio as skipped. 401 maps to TokenInvalidError /
    TokenExpiredError and 426 to AddonOutdatedError exactly like the pull.
    """
    clean = []
    for raw in ids or []:
        try:
            clean.append(sanitize_entry_id(raw))
        except SyncError:
            continue
    if not clean:
        raise SyncError("No valid entry ids to fetch audio for.")
    if len(clean) > AUDIO_BATCH:
        raise SyncError("At most %d entries fit in one audio request." % AUDIO_BATCH)
    body = {"ids": clean}
    if set_id is not None:
        body["set"] = set_id
    if speed is not None:
        body["speed"] = float("%g" % speed)
    if force:
        body["force"] = True
    url = server_url.rstrip("/") + "/api/anki-sync/audio"
    headers = {"Authorization": "Bearer " + token, "Content-Type": "application/json"}
    if addon_version:
        headers["X-GA-Addon-Version"] = addon_version
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), headers=headers, method="POST")
    open_fn = opener or urllib.request.urlopen
    try:
        with open_fn(req, timeout=timeout) as res:
            payload = json.loads(res.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code == 401:
            _raise_for_401(e)
        if e.code == 404:
            return None
        raise _http_sync_error(e) from e
    except urllib.error.URLError as e:
        raise SyncError("Could not reach the server: %s" % e.reason) from e
    out = {}
    for entry in payload.get("entries") or []:
        if not isinstance(entry, dict):
            continue
        raw_id = entry.get("id")
        b64 = entry.get("audioBase64")
        if not b64 or not isinstance(raw_id, str):
            continue
        try:
            entry_id = sanitize_entry_id(raw_id)
        except SyncError:
            continue
        out[entry_id] = b64
    return out


# --- writing notes into the collection (mw.col API, Anki 2.1.50+) ---


def entry_word(entry):
    """The target-language word — canonical `word`, legacy `german` alias."""
    v = entry.get("word")
    return v if v is not None else entry.get("german")


def entry_sentence(entry):
    """The sample sentence — canonical `sentenceTarget`, legacy `sentenceDe`."""
    v = entry.get("sentenceTarget")
    return v if v is not None else entry.get("sentenceDe")


def note_fields(entry, audio_file):
    return {
        "Word": escape_field(entry_word(entry)),
        "Translation": escape_field(entry.get("translation")),
        "SentenceTarget": escape_field(entry_sentence(entry)),
        "SentenceTrans": escape_field(entry.get("sentenceTrans")),
        "Audio": "[sound:%s]" % audio_file if audio_file else "",
    }


def save_model(col, model):
    """Persist a changed notetype — update_dict on modern Anki, save on 2.1.x."""
    if hasattr(col.models, "update_dict"):
        col.models.update_dict(model)
    else:
        col.models.save(model)


def ensure_model(col, deck_id=None):
    """The "genau.academy" notetype — same name, fields and templates as
    the .apkg export. Created when missing (pinned to `deck_id` when given, so
    even notes added through Anki's Add dialog land in the sync deck). An
    EXISTING notetype is upgraded in place (anki-card-front-context): missing
    fields are added and the known templates' qfmt/afmt are reset to
    CARD_TEMPLATES, so installs with an older notetype get the current card
    layout on the next sync. target-language-beta: the old field/template
    names (German/SentenceDe, "Translation → DE"/"DE → Translation") are
    renamed in place — same ords, so existing notes keep their content.
    Anything extra the user added (fields, templates) is kept."""
    model = col.models.by_name(MODEL_NAME)
    if model is None:
        model = col.models.new(MODEL_NAME)
        for name in FIELD_NAMES:
            col.models.add_field(model, col.models.new_field(name))
        for tmpl in CARD_TEMPLATES:
            t = col.models.new_template(tmpl["Name"])
            t["qfmt"] = tmpl["Front"]
            t["afmt"] = tmpl["Back"]
            if deck_id:
                t["did"] = deck_id
            col.models.add_template(model, t)
        if deck_id:
            model["did"] = deck_id
        model["css"] = MODEL_CSS
        col.models.add_dict(model)
        return col.models.by_name(MODEL_NAME)
    changed = False
    # target-language-beta: rename the legacy field names in place first, so
    # no duplicate "Word" field is added next to an old "German" one.
    for f in model["flds"]:
        new_name = FIELD_RENAMES.get(f["name"])
        if new_name and new_name not in {g["name"] for g in model["flds"]}:
            f["name"] = new_name
            changed = True
    field_names = {f["name"] for f in model["flds"]}
    for name in FIELD_NAMES:
        if name not in field_names:
            col.models.add_field(model, col.models.new_field(name))
            changed = True
    # Same for the legacy template names.
    for tmpl in model["tmpls"]:
        new_name = TEMPLATE_RENAMES.get(tmpl["name"])
        if new_name and new_name not in {t["name"] for t in model["tmpls"]}:
            tmpl["name"] = new_name
            changed = True
    tmpls = {t["name"]: t for t in model["tmpls"]}
    for tmpl in CARD_TEMPLATES:
        t = tmpls.get(tmpl["Name"])
        if t is None:
            t = col.models.new_template(tmpl["Name"])
            t["qfmt"] = tmpl["Front"]
            t["afmt"] = tmpl["Back"]
            col.models.add_template(model, t)
            changed = True
        elif t["qfmt"] != tmpl["Front"] or t["afmt"] != tmpl["Back"]:
            t["qfmt"] = tmpl["Front"]
            t["afmt"] = tmpl["Back"]
            changed = True
    if changed:
        save_model(col, model)
    return model


def write_media(col, filename, data):
    """Write `filename` into the media folder, replacing any existing file.

    Modern write_data() (backend add_media_file) renames on a name conflict
    instead of overwriting, and media sync only uploads files whose media-DB
    entry changed — so an existing file must be removed through the media API
    first, or a regenerated sound keeps the old bytes and never reaches
    AnkiWeb/mobile."""
    import os

    media = col.media
    if hasattr(media, "write_data"):
        if hasattr(media, "have"):
            exists = media.have(filename)
        else:
            exists = os.path.exists(os.path.join(media.dir(), filename))
        if exists:
            if hasattr(media, "trash_files"):
                media.trash_files([filename])
            else:
                os.remove(os.path.join(media.dir(), filename))
        media.write_data(filename, data)
    else:  # older 2.1.x media managers: write into the media dir directly
        with open(os.path.join(media.dir(), filename), "wb") as f:
            f.write(data)


def find_note_ids_by_guid(col, guid):
    """Ids of notes carrying this guid.

    `guid:` is NOT an Anki search key — on a real collection
    find_notes("guid:…") silently matches nothing, which made the
    already-present dedup against .apkg-imported notes a no-op (and add_note
    happily accepted a duplicate guid). So on real collections the guid is
    looked up read-only through the collection's own db proxy; the fake
    collections in the tests have no `db` and answer the search instead.
    """
    db = getattr(col, "db", None)
    if db is not None and hasattr(db, "scalar"):
        row = db.scalar("SELECT id FROM notes WHERE guid = ?", guid)
        return [row] if row else []
    return col.find_notes("guid:%s" % guid)


def drop_cards_except(col, note, keep_ord):
    """One-way sync: a note this sync JUST added keeps only the ord-0
    ("Translation → Target") card; the other generated cards are removed.

    Only ever called on new notes in the same sync run — existing notes'
    cards are never deleted or modified (nothing is ever deleted from Anki).
    """
    extra = [c.id for c in note.cards() if getattr(c, "ord", 0) != keep_ord]
    if not extra:
        return
    if hasattr(col, "remove_cards"):
        col.remove_cards(extra)
    else:  # 2.1.x name
        col.rem_cards(extra)


def move_cards_to_deck(col, note, deck_id):
    """Force a note's cards into the sync deck.

    Anki places a new card in the card template's `did` when the notetype has
    one pinned (GUI-created model, or a model imported from an .apkg whose deck
    is absent) — the deck id passed to add_note is only a fallback. So after
    add/update, explicitly move our own note's cards into the payload deck:
    this is what lands the synced words in the server's dated
    "genau.academy::<Language>::<date>" deck instead of Default, and
    repairs cards a previous sync misplaced there.
    """
    if hasattr(col, "set_deck"):
        col.set_deck([c.id for c in note.cards()], deck_id)


# anki-archive-sync: collection operation helpers for the archive phase.
# See ADR-1 (public Anki APIs) and ADR-4 (tracking tag) in
# docs/sdlc/2026-12-30-anki-archive-sync/research.md.

ARCHIVE_SUSPEND_TAG = "ga_arch_suspended"


def suspend_note_cards(col, note):
    """Suspend all cards of a note via the public scheduler API."""
    card_ids = [c.id for c in note.cards()]
    if card_ids:
        col.sched.suspend_cards(card_ids)


def unsuspend_note_cards(col, note):
    """Unsuspend all cards of a note via the public scheduler API."""
    card_ids = [c.id for c in note.cards()]
    if card_ids:
        col.sched.unsuspend_cards(card_ids)


def delete_notes_by_tag(col, tag):
    """Find notes by tag and delete them via col.remove_notes().
    Returns the count deleted. Used ONLY for global tombstones
    (scope == "global", ADR-6)."""
    note_ids = col.find_notes("tag:%s" % tag)
    if note_ids:
        col.remove_notes(note_ids)
    return len(note_ids)


def apply_archive_signal(col, archived_payload):
    """Process the archived payload against the collection.

    - words: suspend cards, add ARCHIVE_SUSPEND_TAG to note
    - tombstones with scope='global': delete notes (ADR-6 exception)
    - tombstones with scope='set:<id>': suspend cards only (ADR-6)
    - sets array: informational only (server cascades to words)

    All entry ids are validated with sanitize_entry_id() before use.
    Returns {"suspended": n, "deleted": n, "skipped": n,
    "archived_notes": n}, where archived_notes counts unique notes.
    """
    result = {"suspended": 0, "deleted": 0, "skipped": 0, "archived_notes": 0}
    archived_note_ids = set()
    payload = archived_payload or {}

    def _suspend_by_entry_id(entry_id):
        """Suspend the matching note and return its id set, or an empty set."""
        tag = "ga_%s" % entry_id
        old_tag = "lls_%s" % entry_id
        note_ids = col.find_notes("tag:%s" % tag) or col.find_notes("tag:%s" % old_tag)
        if not note_ids:
            return set()
        note = col.get_note(note_ids[0])
        suspend_note_cards(col, note)
        if ARCHIVE_SUSPEND_TAG not in note.tags:
            note.tags = note.tags + [ARCHIVE_SUSPEND_TAG]
            col.update_note(note)
        return {note_ids[0]}

    # words: suspend cards + tracking tag
    for entry in payload.get("words") or []:
        if not isinstance(entry, dict):
            result["skipped"] += 1
            continue
        raw_id = entry.get("id")
        try:
            entry_id = sanitize_entry_id(raw_id)
        except SyncError:
            result["skipped"] += 1
            continue
        suspended_ids = _suspend_by_entry_id(entry_id)
        if suspended_ids:
            result["suspended"] += 1
            archived_note_ids.update(suspended_ids)
        else:
            result["skipped"] += 1

    # tombstones: global → delete, set → suspend only (ADR-6)
    for tomb in payload.get("tombstones") or []:
        if not isinstance(tomb, dict):
            result["skipped"] += 1
            continue
        raw_id = tomb.get("entryId")
        scope = tomb.get("scope")
        try:
            entry_id = sanitize_entry_id(raw_id)
        except SyncError:
            result["skipped"] += 1
            continue
        if scope == "global":
            deleted = delete_notes_by_tag(col, "ga_%s" % entry_id)
            if deleted:
                result["deleted"] += deleted
            else:
                result["skipped"] += 1
        elif scope and scope.startswith("set:"):
            suspended_ids = _suspend_by_entry_id(entry_id)
            if suspended_ids:
                result["suspended"] += 1
                archived_note_ids.update(suspended_ids)
            else:
                result["skipped"] += 1
        else:
            result["skipped"] += 1

    result["archived_notes"] = len(archived_note_ids)
    return result


def unsuspend_restored(col, archived_payload):
    """Unsuspend notes carrying ARCHIVE_SUSPEND_TAG whose entry is no
    longer archived (restored on the server).

    ADR-4: finds notes by tag:ga_arch_suspended, extracts the entry id
    from their ga_<id> tag (cross-referenced sibling tag), and unsuspends
    those NOT in the archived words list and NOT in a global tombstone.
    Removes the tracking tag when unsuspending.

    Returns the unsuspended count.
    """
    payload = archived_payload or {}
    # Build the set of currently-archived entry ids
    archived_ids = set()
    for entry in payload.get("words") or []:
        if isinstance(entry, dict) and entry.get("id"):
            archived_ids.add(entry["id"])
    # Build the set of globally-tombstoned entry ids (these will be
    # deleted by apply_archive_signal, not unsuspended)
    tombstoned_ids = set()
    for tomb in payload.get("tombstones") or []:
        if isinstance(tomb, dict) and tomb.get("scope") == "global" and tomb.get("entryId"):
            tombstoned_ids.add(tomb["entryId"])

    count = 0
    note_ids = col.find_notes("tag:%s" % ARCHIVE_SUSPEND_TAG)
    for nid in note_ids:
        note = col.get_note(nid)
        # Extract entry id from the ga_<id> or lls_<id> tag
        entry_id = None
        for tag in note.tags:
            if tag.startswith("ga_") and tag != ARCHIVE_SUSPEND_TAG:
                entry_id = tag[3:]
                break
            if tag.startswith("lls_"):
                entry_id = tag[4:]
                break
        if entry_id is None:
            continue  # cannot cross-reference — skip
        if entry_id in archived_ids or entry_id in tombstoned_ids:
            continue  # still archived or will be deleted
        unsuspend_note_cards(col, note)
        note.tags = [t for t in note.tags if t != ARCHIVE_SUSPEND_TAG]
        col.update_note(note)
        count += 1
    return count


def _media_has(col, filename):
    """Whether the collection already holds `filename` (old managers: on disk)."""
    import os

    media = col.media
    if hasattr(media, "have"):
        return bool(media.have(filename))
    return os.path.exists(os.path.join(media.dir(), filename))


def _write_note(col, entry, entry_id, fields, set_id, deck_id, model, cards_mode, result, replace_audio=True):
    """Upsert one note and return (note, is_new); note is None when the guid
    belongs to a note this sync does not own (.apkg import).

    Shared by the inline path (sync_collection) and the notes-first path
    (sync_notes), so both dedup identically: `ga_<id>` tag first, then the
    content guid. `replace_audio=False` leaves an existing note's Audio field
    alone (a new note still takes `fields`, which carries "" in the notes-first
    phase) — nothing is ever deleted.
    """
    guid = note_guid(entry_word(entry) or "", set_id=set_id)
    tag = "ga_%s" % entry_id
    old_tag = "lls_%s" % entry_id
    # Check for new tag first, then old tag (for migration)
    ours = col.find_notes("tag:%s" % tag) or col.find_notes("tag:%s" % old_tag)
    if ours:
        note = col.get_note(ours[0])
        # Migrate GUID if it's still the old format
        if note.guid != guid and note.guid.startswith("lls-"):
            note.guid = guid
        # Migrate tag from old to new
        if old_tag in note.tags and tag not in note.tags:
            note.tags = [t.replace(old_tag, tag) if t == old_tag else t for t in note.tags]
        for name in FIELD_NAMES:
            if name == "Audio" and not replace_audio:
                continue  # keep the existing audio field and media file
            note[name] = fields[name]
        col.update_note(note)
        move_cards_to_deck(col, note, deck_id)
        result["updated"] += 1
        return note, False
    by_guid = find_note_ids_by_guid(col, guid)
    if by_guid:
        result["already_present"] += 1
        return None, False
    note = col.new_note(model)
    note.guid = guid
    for name in FIELD_NAMES:
        note[name] = fields[name]
    note.tags = [tag]
    col.add_note(note, deck_id)
    if cards_mode == "one_way":
        drop_cards_except(col, note, keep_ord=0)
    move_cards_to_deck(col, note, deck_id)
    result["added"] += 1
    return note, True


def sync_collection(col, payload, on_progress=None, set_id=None, regenerate_audio=True):
    """Write the pulled payload into the collection. Returns the counts.

    Idempotent: re-syncs update existing notes (found by the `ga_<id>` tag)
    instead of duplicating; notes that predate the sync (same guid but no
    `ga_` tag, e.g. from a .apkg import) are counted as already present and
    left untouched — never moved. Every note the sync owns (added or updated)
    has its cards set to the payload deck. `on_progress(done, total)` is
    called after each entry. Nothing is ever deleted.
    `set_id` (anki-addon-sync-sets) scopes the note guid as "ga-set:<id>" so
    set cards are distinct notes from the same word in the global glossary.
    `regenerate_audio` (anki-audio-speed, default True = historical behavior):
    when False, already-present notes keep their existing Audio field and media
    file untouched — only notes new to Anki get audio written. Text fields of
    existing notes still update either way.
    """
    entries = payload.get("entries") or []
    deck_name = payload.get("deck") or "genau.academy"
    # anki-sync-options: the server tells us which card directions to create —
    # "both" (default, old servers don't send it) or "one_way" (only the
    # native → target card, ord 0, for NEW notes; existing cards untouched).
    cards_mode = payload.get("cards", "both")
    result = {
        "deck": deck_name,
        "total": len(entries),
        "added": 0,
        "updated": 0,
        "already_present": 0,
        "skipped_audio": 0,
        "skipped_invalid": 0,
    }
    if not entries:
        # Empty glossary: report "nothing to sync" without creating the deck.
        return result
    deck_id = col.decks.id(deck_name)
    model = ensure_model(col, deck_id)
    for i, entry in enumerate(entries):
        b64 = entry.get("audioBase64")
        # F-1/F-2: validate the server-provided entry id before using it in
        # the tag, the media filename and the [sound:...] tag. An invalid id
        # (path separators, HTML, etc.) skips this entry — the sync continues
        # with the remaining entries rather than failing everything.
        try:
            entry_id = sanitize_entry_id(entry.get("id"))
        except SyncError:
            result["skipped_invalid"] += 1
            if on_progress:
                on_progress(i + 1, len(entries))
            continue
        tag = "ga_%s" % entry_id
        ours = col.find_notes("tag:%s" % tag)
        # anki-audio-speed: replace the audio of already-present notes only when
        # "regenerate all audio" is ticked; notes new to Anki always get audio.
        replace_audio = regenerate_audio or not ours
        audio_file = None
        if b64 and replace_audio:
            audio_file = "ga_%s.mp3" % entry_id
            write_media(col, audio_file, base64.b64decode(b64))
        elif not b64 and (entry_sentence(entry) or "").strip() and replace_audio:
            # The server synthesizes audio only for entries with a sentence;
            # a null here means that synthesis failed — the note still lands.
            result["skipped_audio"] += 1
        fields = note_fields(entry, audio_file)
        _write_note(col, entry, entry_id, fields, set_id, deck_id, model, cards_mode, result, replace_audio=replace_audio)
        if on_progress:
            on_progress(i + 1, len(entries))
    return result


def _empty_result(deck_name, total):
    """The per-deck counters both write phases report (result_message's shape)."""
    return {
        "deck": deck_name,
        "total": total,
        "added": 0,
        "updated": 0,
        "already_present": 0,
        "skipped_audio": 0,
        "skipped_invalid": 0,
    }


def sync_notes(col, payload, on_progress=None, set_id=None, regenerate_audio=False):
    """Notes-first phase 1: write every note's text, no audio at all.

    Same note shape, guid, `ga_<id>` tag, notetype upgrade, deck move and
    card-direction handling as sync_collection (it shares `_write_note`) — the
    only difference is that no media is written and an existing note's Audio
    field is never touched. A new note gets an empty Audio field.

    Returns {"result": <counters>, "need_audio": [entry_id, …]} in payload
    order: the ids whose audio the second phase must still fetch — the entry has
    a sample sentence and either "regenerate all audio" was ticked, or the
    collection does not hold `ga_<id>.mp3` (new note, or an interrupted sync
    that never wrote it). Nothing is ever deleted.

    `regenerate_audio` defaults to False here (unlike sync_collection's
    historical True): the notes-first phase must not ask the server to
    re-synthesize audio that already exists unless the user asked for it —
    that is the whole saving of the change.
    """
    entries = payload.get("entries") or []
    deck_name = payload.get("deck") or "genau.academy"
    cards_mode = payload.get("cards", "both")
    result = _empty_result(deck_name, len(entries))
    need_audio = []
    if not entries:
        return {"result": result, "need_audio": need_audio}
    deck_id = col.decks.id(deck_name)
    model = ensure_model(col, deck_id)
    for i, entry in enumerate(entries):
        try:
            entry_id = sanitize_entry_id(entry.get("id"))
        except SyncError:
            result["skipped_invalid"] += 1
            if on_progress:
                on_progress(i + 1, len(entries))
            continue
        fields = note_fields(entry, None)
        note, _is_new = _write_note(col, entry, entry_id, fields, set_id, deck_id, model, cards_mode, result, replace_audio=False)
        # Only notes this sync owns can be given audio, and only when the server
        # has a sentence to synthesize.
        if note is not None and (entry_sentence(entry) or "").strip():
            filename = "ga_%s.mp3" % entry_id
            if regenerate_audio or not _media_has(col, filename):
                need_audio.append(entry_id)
        if on_progress:
            on_progress(i + 1, len(entries))
    return {"result": result, "need_audio": need_audio}


def sync_audio(col, payload, audio_map, need_audio, on_progress=None):
    """Notes-first phase 2: write the fetched audio onto notes phase 1 created.

    `audio_map` is {entry_id: base64} from pull_audio; ids it does not hold (the
    server answered null: synthesis failed, audio disabled, no sentence) are
    counted as skipped and the note keeps its empty Audio field — the text is
    already in Anki and the next sync retries. Ids are re-validated, the note is
    found by its `ga_<id>` tag (never created here), and the media file is
    replaced through the media API. Returns {"written": n, "skipped": n}.
    """
    total = len(need_audio)
    written = 0
    skipped = 0
    for i, raw_id in enumerate(need_audio):
        try:
            entry_id = sanitize_entry_id(raw_id)
        except SyncError:
            skipped += 1
            if on_progress:
                on_progress(i + 1, total)
            continue
        b64 = audio_map.get(entry_id)
        note_ids = col.find_notes("tag:ga_%s" % entry_id) if b64 else []
        if not b64 or not note_ids:
            skipped += 1
            if on_progress:
                on_progress(i + 1, total)
            continue
        try:
            data = base64.b64decode(b64)
        except (ValueError, TypeError):
            skipped += 1
            if on_progress:
                on_progress(i + 1, total)
            continue
        filename = "ga_%s.mp3" % entry_id
        write_media(col, filename, data)
        note = col.get_note(note_ids[0])
        note["Audio"] = "[sound:%s]" % filename
        col.update_note(note)
        written += 1
        if on_progress:
            on_progress(i + 1, total)
    return {"written": written, "skipped": skipped}


# --- anki-addon-sync-sets: the full sync — global glossary + every listed set ---


class ProgressTracker:
    """Maps per-deck on_progress(done, total, label) to overall 0-100% progress.

    anki-sync-tts-mistral: the progress dialog should be determinate from the
    start. The caller fetches each deck's word count upfront (pull_count for
    the global glossary, wordCount from pull_sets for sets), builds the ordered
    deck list, and wraps sync_all's per-deck callback with this tracker. The
    tracker detects deck transitions by watching the phase label and maps
    per-deck (done, total) to (cumulative_done + done, grand_total).

    Usage:
        tracker = ProgressTracker([("glossary", 81), ("Travel", 50), ("Food", 30)])
        ui_cb = lambda done, total, label: update_dialog(done, total, label)
        sync.sync_all(col, url, token, on_progress=tracker.wrap(ui_cb))
    """

    def __init__(self, deck_totals):
        """deck_totals: ordered list of (deck_key, word_count) tuples.

        deck_key matches the short deck name used in phase labels (e.g.
        "glossary" for the global pull, or the set's short deck name).
        """
        self.deck_totals = list(deck_totals)
        self.grand_total = sum(t for _, t in deck_totals)
        self._completed = 0  # sum of totals for fully-processed decks
        self._current_idx = 0
        self._last_label = None

    def wrap(self, ui_callback):
        """Wrap a UI callback so it receives (overall_done, grand_total, label)."""
        def cb(done, total, label=None):
            # Detect deck transition: label changed to a different deck's phase.
            if label and self._last_label and label != self._last_label:
                new_deck = self._extract_deck(label)
                old_deck = self._extract_deck(self._last_label)
                if new_deck and old_deck and new_deck != old_deck:
                    for i, (key, _) in enumerate(self.deck_totals):
                        if key == new_deck or short_deck_name(key) == new_deck:
                            if i > self._current_idx:
                                for j in range(self._current_idx, i):
                                    self._completed += self.deck_totals[j][1]
                                self._current_idx = i
                            break
            self._last_label = label
            overall_done = min(self._completed + done, self.grand_total)
            ui_callback(overall_done, self.grand_total, label)
        return cb

    def _extract_deck(self, label):
        """Extract the deck name from a phase label like 'Downloading X…' or 'Writing X…'."""
        if not label:
            return None
        for prefix in ("Downloading ", "Writing "):
            if label.startswith(prefix):
                return label[len(prefix):].rstrip("…").strip()
        return label


# notes-first-audio: the two phase labels the progress dialog shows (English
# only, like every add-on string). They carry no server-provided text.
PHASE_NOTES = "Writing notes…"
PHASE_AUDIO = "Generating audio…"
PHASE_MIGRATION = "Migration in progress…"
PHASE_ARCHIVE = "Checking archive changes…"


def _progress_unit(label):
    """Return the counter unit used by the progress dialog for a phase."""
    if label == PHASE_MIGRATION:
        return "phases"
    if label == PHASE_ARCHIVE:
        return "entries"
    return "cards"


def _phase(on_progress, label):
    """Adapt sync_all's on_progress(done, total, label) to a phase callback."""
    if on_progress is None:
        return None
    return lambda done, total: on_progress(done, total, label)


def _push_deck_notes(col, server_url, token, set_id, on_progress, timeout, opener, addon_version, speed, force, regenerate_audio):
    """Phase 1 for one deck: text-only pull + note write.

    Returns {"payload", "result", "need_audio", "inline"}. `inline` is True when
    the server ignored `?audio=0` (a pre-notes-first server): the payload carried
    base64 audio, so it was written by `sync_collection` exactly as before and
    there is no audio phase for this deck (AC7 fallback).
    """
    payload = pull_all(
        server_url, token,
        timeout=timeout, opener=opener, addon_version=addon_version,
        set_id=set_id, speed=speed, force=force, audio=False,
    )
    entries = payload.get("entries") or []
    if any(entry.get("audioBase64") for entry in entries):
        result = sync_collection(
            col, payload, on_progress=on_progress, set_id=set_id,
            regenerate_audio=regenerate_audio,
        )
        return {"payload": payload, "result": result, "need_audio": [], "inline": True}
    written = sync_notes(
        col, payload, on_progress=on_progress, set_id=set_id,
        regenerate_audio=regenerate_audio,
    )
    return {"payload": payload, "result": written["result"], "need_audio": written["need_audio"], "inline": False}


def _pull_set_once(col, server_url, token, s, on_progress, timeout, opener, addon_version, speed=None, force=False, regenerate_audio=True):
    """Pull one set (?set=<id>) and write its notes. Returns the phase-1 dict."""
    return _push_deck_notes(
        col, server_url, token, s.get("id"), on_progress, timeout, opener,
        addon_version, speed, force, regenerate_audio,
    )


def _retry_once(fn):
    """Run `fn` with ONE extra attempt on a SyncError (two calls at most).

    Returns (value, error): error is None on success, the last SyncError when the
    second attempt failed too. Token errors always propagate — a bad token fails
    everything (as in 1.1.0), so it is never swallowed into a per-deck failure.
    """
    try:
        return fn(), None
    except (TokenInvalidError, TokenExpiredError):
        raise
    except SyncError:
        pass
    try:
        return fn(), None
    except (TokenInvalidError, TokenExpiredError):
        raise
    except SyncError as e:
        return None, e


LEGACY_MODEL_NAME = "LL Language Stories"
LEGACY_DECK_PREFIX = "Language Skill Up::"
NEW_DECK_PREFIX = "genau.academy::"


def _legacy_media_filenames(col):
    """Return sorted legacy audio filenames directly in Anki's media dir.

    This is deliberately read-only and uses the public ``media.dir()`` API,
    which is available on Anki 2.1.50 (unlike ``media.files()``).
    """
    media_dir = col.media.dir()
    return sorted(
        filename
        for filename in os.listdir(media_dir)
        if filename.startswith("lls_")
        and filename.endswith(".mp3")
        and os.path.isfile(os.path.join(media_dir, filename))
    )


def _deck_name_id_pairs(entries):
    """Normalize native DeckNameId objects and legacy tuple pairs."""
    pairs = []
    for entry in entries:
        if isinstance(entry, (tuple, list)):
            name, deck_id = entry
        else:
            name, deck_id = entry.name, entry.id
        pairs.append((name, deck_id))
    return pairs


def _legacy_deck_name_id_pairs(col):
    """Return ``(name, id)`` pairs for legacy decks using public APIs."""
    return [
        (name, deck_id)
        for name, deck_id in _deck_name_id_pairs(
            col.decks.all_names_and_ids()
        )
        if name.startswith(LEGACY_DECK_PREFIX)
    ]


def has_legacy_data(col):
    """Detect old-format data without changing the collection.

    Detection is intentionally separate from migration so a clean sync does
    not run destructive fallback logic or emit a migration progress label.
    """
    if col.models.by_name(LEGACY_MODEL_NAME) is not None:
        return True
    if _legacy_deck_name_id_pairs(col):
        return True
    if col.find_notes("tag:lls_*"):
        return True
    return bool(_legacy_media_filenames(col))


def migrate_notetype(col):
    """Rename the notetype from 'LL Language Stories' to 'genau.academy'
    in place (same MODEL_ID). Idempotent. Existing notes keep their content
    because field ords, templates, and model ID are unchanged."""
    old_name = "LL Language Stories"
    new_name = MODEL_NAME  # "genau.academy"
    model = col.models.by_name(old_name)
    if model and model["name"] != new_name:
        model["name"] = new_name
        save_model(col, model)


def _cards_in_deck(col, deck_id):
    """Return card ids currently in ``deck_id`` using public Anki APIs."""
    return [
        card_id
        for card_id in col.find_cards("")
        if col.get_card(card_id).current_deck_id() == deck_id
    ]


def _deck_depth(name):
    return name.count("::")


def _filtered_descendant_names(col, name):
    """Return filtered descendants that a parent rename/removal must protect."""
    prefix = name + "::"
    return [
        child_name
        for child_name, _deck_id in _deck_name_id_pairs(
            col.decks.all_names_and_ids()
        )
        if child_name.startswith(prefix)
        and (col.decks.by_name(child_name) or {}).get("type", 0) != 0
    ]


def _merge_deck_into_target(col, old_name, old_id, target_id):
    """Move a legacy deck's cards and remove only its empty old deck."""
    card_ids = _cards_in_deck(col, old_id)
    if card_ids:
        col.set_deck(card_ids=card_ids, deck_id=target_id)
    if _cards_in_deck(col, old_id):
        raise SyncError("Could not move every card out of legacy deck %s" % old_name)
    child_prefix = old_name + "::"
    if any(
        name.startswith(child_prefix)
        for name, _deck_id in _deck_name_id_pairs(
            col.decks.all_names_and_ids()
        )
    ):
        raise SyncError("Legacy deck %s still has child decks" % old_name)
    # The source is empty and has no children: this is merge cleanup, not the
    # destructive fallback for a failed rename/merge.
    col.decks.remove([old_id])
    if col.decks.by_name(old_name) is not None:
        raise SyncError("Legacy deck %s remains after merge cleanup" % old_name)


def _fallback_failed_decks(col, failed_pairs):
    """Remove failed legacy decks after revalidating their current identity.

    Returns True when at least one deck was removed. Stale ids and decks that
    became filtered are skipped rather than guessed at.
    """
    removed = False
    for _name, deck_id in sorted(
        failed_pairs, key=lambda pair: _deck_depth(pair[0]), reverse=True
    ):
        current_name = next(
            (
                name
                for name, current_id in _legacy_deck_name_id_pairs(col)
                if current_id == deck_id
            ),
            None,
        )
        if current_name is None:
            continue
        deck = col.decks.by_name(current_name)
        if deck is not None and deck.get("type", 0) != 0:
            continue
        if _filtered_descendant_names(col, current_name):
            # Removing the parent would also remove this protected deck.
            continue
        try:
            # This is the owner-approved destructive fallback. Revalidation
            # above is intentionally immediate and uses only public APIs.
            col.decks.remove([deck_id])
            if col.decks.by_name(current_name) is not None:
                continue
        except Exception:
            continue
        removed = True
    return removed


def migrate_decks(col):
    """Migrate legacy deck names without deleting target or unrelated decks.

    Renames are attempted shallowest-first so Anki can update descendants.
    Target collisions are merged deepest-first, with a fresh enumeration after
    every mutation. Filtered or blocked decks are returned as structured
    migration issues and left alone.
    """
    issues = []
    while True:
        pairs = _legacy_deck_name_id_pairs(col)
        if not pairs:
            break
        normal = []
        for name, deck_id in pairs:
            deck = col.decks.by_name(name)
            if deck is not None and deck.get("type", 0) != 0:
                issue = {"deck": name, "error": "Filtered deck migration is not supported"}
                if issue not in issues:
                    issues.append(issue)
            else:
                normal.append((name, deck_id))
        # A parent rename would also rename filtered descendants. Block the
        # outermost affected subtree and report the parent accurately.
        blocked_roots = []
        for name, _deck_id in sorted(normal, key=lambda pair: _deck_depth(pair[0])):
            if any(name.startswith(root + "::") for root in blocked_roots):
                continue
            filtered_children = _filtered_descendant_names(col, name)
            if filtered_children:
                blocked_roots.append(name)
                issue = {
                    "deck": name,
                    "error": "Migration blocked by filtered descendant decks: %s" % ", ".join(filtered_children),
                }
                if issue not in issues:
                    issues.append(issue)
        if blocked_roots:
            # The parent issue names the filtered descendants; avoid duplicate
            # child issues and keep every normal descendant in place too.
            issues = [
                issue for issue in issues
                if not any(issue["deck"].startswith(root + "::") for root in blocked_roots)
            ]
            normal = [
                pair for pair in normal
                if not any(
                    pair[0] == root or pair[0].startswith(root + "::")
                    for root in blocked_roots
                )
            ]
        if not normal:
            break

        rename_errors = []
        failed_merges = []
        renamed = False
        for name, deck_id in sorted(normal, key=lambda pair: _deck_depth(pair[0])):
            new_name = NEW_DECK_PREFIX + name[len(LEGACY_DECK_PREFIX):]
            if col.decks.id_for_name(new_name) is not None:
                continue
            try:
                col.decks.rename(deck_id, new_name)
            except Exception as exc:
                # A parent rename can collide with a child target. Try the
                # deepest collisions below before surfacing this error.
                rename_errors.append((name, deck_id, exc))
                continue
            renamed = True
            break
        if renamed:
            continue

        merged = False
        for name, deck_id in sorted(
            normal, key=lambda pair: _deck_depth(pair[0]), reverse=True
        ):
            new_name = NEW_DECK_PREFIX + name[len(LEGACY_DECK_PREFIX):]
            target_id = col.decks.id_for_name(new_name)
            if target_id is None:
                continue
            try:
                _merge_deck_into_target(col, name, deck_id, target_id)
            except (SyncError, RuntimeError) as exc:
                # Only an attempted target-collision merge can authorize the
                # destructive fallback. API/programming errors surface instead.
                failed_merges.append((name, deck_id, exc))
                continue
            merged = True
            break
        if merged:
            continue
        if failed_merges:
            failed_pairs = [(name, deck_id) for name, deck_id, _exc in failed_merges]
            if _fallback_failed_decks(col, failed_pairs):
                # Re-enumerate: a parent fallback can remove descendant decks.
                continue
            # A stale id, a filtered deck, or a failed removal is surfaced;
            # never guess and delete something else.
            raise failed_merges[0][2]
        if rename_errors:
            # A rename without an attempted merge is not a deletion signal.
            raise rename_errors[0][2]
        # No safe operation remains; filtered decks were already returned.
        break
    return issues


def migrate_notes(col):
    """Migrate legacy note tags and Audio references."""
    for nid in col.find_notes("tag:lls_*"):
        note = col.get_note(nid)
        new_tags = []
        for tag in note.tags:
            if tag.startswith("lls_"):
                new_tags.append("ga_" + tag[4:])
            else:
                new_tags.append(tag)
        note.tags = new_tags
        if "Audio" in note.keys() and note["Audio"]:
            note["Audio"] = re.sub(r"(?i)(\[sound:)lls_", r"\1ga_", note["Audio"])
        col.update_note(note)


def migrate_media(col):
    """Migrate legacy media files using the public Anki 2.1.50 surface.

    Old files are retained, and an existing destination is never overwritten.
    """
    media_dir = col.media.dir()
    for filename in _legacy_media_filenames(col):
        new_filename = "ga_" + filename[4:]
        if col.media.have(new_filename) or os.path.exists(os.path.join(media_dir, new_filename)):
            # Check both the media DB and disk: write_data() may otherwise
            # create a _2 duplicate for an untracked but existing file.
            continue
        with open(os.path.join(media_dir, filename), "rb") as f:
            data = f.read()
        col.media.write_data(new_filename, data)
        # The old file is deliberately retained per the never-delete rule.


def migrate_notes_and_media(col):
    """Compatibility wrapper for the original combined migration operation."""
    migrate_notes(col)
    migrate_media(col)


def migrate_collection(col, on_progress=None):
    """Run all migrations and return structured migration issues.

    The optional callback reports the four fixed phases after each successful
    phase: notetype, decks, notes, and media.
    """
    migrate_notetype(col)
    if on_progress is not None:
        on_progress(1, 4)
    issues = migrate_decks(col)
    if on_progress is not None:
        on_progress(2, 4)
    migrate_notes(col)
    if on_progress is not None:
        on_progress(3, 4)
    migrate_media(col)
    if on_progress is not None:
        on_progress(4, 4)
    return issues


def sync_all(col, server_url, token, on_progress=None, timeout=120, opener=None, addon_version=None, speed=None, force=False, regenerate_audio=False, deck_totals=None):
    """One sync click, in two phases: every note first, then the audio.

    Phase 1 (notes) pulls the global glossary and then every sync-enabled
    personal set text-only (`?audio=0`) and writes the notes with
    `sync_notes` — no TTS server-side, so the notes land fast and an
    interruption still leaves a complete set of notes. Phase 2 (audio) runs only
    after every deck's notes are written: for each deck it asks
    POST /api/anki-sync/audio for the ids that still need audio (new notes, or
    every note with a sentence when "regenerate all audio" is ticked) in
    chunks of AUDIO_BATCH and writes the media files. An unchanged re-sync
    therefore requests no audio at all (AC4).

    A server that predates `?audio=0` ignores it and inlines base64 audio; that
    deck is then written by `sync_collection` exactly as before, single-phase
    (AC7). A missing audio endpoint (404) or a failing audio request keeps the
    notes and is reported in the deck's `skipped_audio` / `failures`.

    Returns {"decks": [per-deck results], "failures": [{"deck", "error"}]}.
    `regenerate_audio` defaults to False here: "regenerate all audio" is an
    explicit opt-in (the dialog's checkbox starts unticked), and without it an
    unchanged re-sync must cost no TTS at all (AC4). The inline fallback keeps
    the same flag, so an old server's re-sync also leaves existing audio alone.
    `deck_totals` ([(deck_key, word_count)], the counts the dialog already has)
    fixes the notes-phase total; without it the total grows as decks arrive.
    `on_progress(done, total, label)` carries sync.PHASE_NOTES or
    sync.PHASE_AUDIO, cumulative across decks within a phase, plus a
    "Downloading <deck>…" line before each pull. Nothing is ever deleted.
    """
    decks = []
    failures = []
    pending = []
    notes_total = sum(t for _key, t in deck_totals) if deck_totals else 0
    notes_done = 0

    def emit(done, total, label):
        if on_progress:
            on_progress(done, max(total, 1), label)

    # Detect legacy data read-only before migration. The four-phase label is
    # emitted only for legacy collections with a progress caller.
    legacy_data = has_legacy_data(col)
    if legacy_data and on_progress is not None:
        emit(0, 4, PHASE_MIGRATION)
        migration_issues = migrate_collection(
            col,
            on_progress=lambda done, total: emit(done, total, PHASE_MIGRATION),
        )
    else:
        migration_issues = migrate_collection(col)
    failures.extend(migration_issues or [])

    def notes_phase(label, set_id, pull):
        nonlocal notes_done, notes_total
        emit(notes_done, notes_total, "Downloading %s…" % short_deck_name(label))
        base = notes_done

        def cb(done, total):
            emit(base + done, notes_total or (base + (total or 0)), PHASE_NOTES)

        out = pull(cb)
        notes_done = base + len(out["payload"].get("entries") or [])
        if not deck_totals:
            notes_total += len(out["payload"].get("entries") or [])
        emit(notes_done, notes_total, PHASE_NOTES)
        return out

    # ---- Phase 1: notes only ----
    out = notes_phase(
        "glossary", None,
        lambda cb: _push_deck_notes(col, server_url, token, None, cb, timeout, opener, addon_version, speed, force, regenerate_audio),
    )
    decks.append(out["result"])
    if out["need_audio"]:
        pending.append({"result": out["result"], "payload": out["payload"], "need_audio": out["need_audio"], "set_id": None})

    sets = None
    try:
        sets = pull_sets(server_url, token, timeout=timeout, opener=opener, addon_version=addon_version)
    except (TokenInvalidError, TokenExpiredError):
        raise
    except SyncError:
        try:
            sets = pull_sets(server_url, token, timeout=timeout, opener=opener, addon_version=addon_version)
        except (TokenInvalidError, TokenExpiredError):
            raise
        except SyncError as e:
            failures.append({"deck": "Set list", "error": str(e)})
            sets = []

    for s in sets or []:
        deck_name = s.get("deck") or s.get("name") or s.get("id") or "set"
        try:
            out, err = _retry_once(lambda: notes_phase(
                deck_name, s.get("id"),
                lambda cb: _pull_set_once(col, server_url, token, s, cb, timeout, opener, addon_version, speed=speed, force=force, regenerate_audio=regenerate_audio),
            ))
        except (TokenInvalidError, TokenExpiredError):
            raise
        if err is not None:
            failures.append({"deck": deck_name, "error": str(err)})
            continue
        decks.append(out["result"])
        if out["need_audio"]:
            pending.append({"result": out["result"], "payload": out["payload"], "need_audio": out["need_audio"], "set_id": s.get("id")})

    # ---- Archive phase (ADR-2: after notes, before audio) ----
    # Consumes the server's archive signal: suspends cards for archived
    # entries, unsuspends restored ones, deletes notes for global
    # clear-all tombstones. A 404 (old server) or any SyncError skips
    # the archive phase without aborting the sync.
    archive_result = {"suspended": 0, "unsuspended": 0, "deleted": 0, "skipped": 0, "archived_notes": 0}
    try:
        archive_cb = None
        if on_progress:
            archive_cb = lambda done, total: emit(done, total, PHASE_ARCHIVE)
        archived_payload = pull_archived_all(
            server_url, token, timeout=timeout, opener=opener, addon_version=addon_version,
            on_progress=archive_cb,
        )
        if archived_payload is not None:
            applied = apply_archive_signal(col, archived_payload)
            unsuspended = unsuspend_restored(col, archived_payload)
            archive_result["suspended"] = applied["suspended"]
            archive_result["deleted"] = applied["deleted"]
            archive_result["skipped"] = applied["skipped"]
            archive_result["archived_notes"] = applied.get("archived_notes", 0)
            archive_result["unsuspended"] = unsuspended
            archive_words = archived_payload.get("words") or []
            archive_tombstones = archived_payload.get("tombstones") or []
            if archive_words or archive_tombstones:
                emit(
                    len(archive_words) + len(archive_tombstones),
                    _archive_total(archived_payload),
                    PHASE_ARCHIVE,
                )
    except (TokenInvalidError, TokenExpiredError):
        raise  # token errors always propagate
    except SyncError as e:
        # Archive phase failure should NOT abort the sync — log and continue.
        failures.append({"deck": "Archive", "error": str(e)})

    if not pending:
        return {"decks": decks, "failures": failures, "archive": archive_result}

    # ---- Phase 2: audio for the notes that still need it ----
    audio_total = sum(len(p["need_audio"]) for p in pending)
    audio_done = 0
    for item in pending:
        ids = item["need_audio"]
        deck_name = item["payload"].get("deck") or "genau.academy"
        item["result"]["audio_written"] = 0
        for start in range(0, len(ids), AUDIO_BATCH):
            chunk = ids[start:start + AUDIO_BATCH]
            def pull_audio_chunk():
                emit(audio_done, audio_total, PHASE_AUDIO)
                return pull_audio(
                    server_url, token, chunk, timeout=timeout, opener=opener,
                    addon_version=addon_version, set_id=item["set_id"], speed=speed, force=force,
                )

            audio_map, err = _retry_once(pull_audio_chunk)
            if err is not None:
                # The notes are already in Anki; report the audio and move on.
                failures.append({"deck": deck_name, "error": str(err)})
                item["result"]["skipped_audio"] += len(chunk)
                audio_done += len(chunk)
                emit(audio_done, audio_total, PHASE_AUDIO)
                continue
            if audio_map is None:
                # The server has no audio endpoint (404): the notes stay, the
                # audio is reported as skipped and the next sync retries it.
                item["result"]["skipped_audio"] += len(chunk)
                audio_done += len(chunk)
                emit(audio_done, audio_total, PHASE_AUDIO)
                continue
            base = audio_done

            def audio_cb(done, total, _base=base):
                emit(_base + done, audio_total, PHASE_AUDIO)

            written = sync_audio(col, item["payload"], audio_map, chunk, on_progress=audio_cb)
            item["result"]["audio_written"] += written["written"]
            item["result"]["skipped_audio"] += written["skipped"]
            audio_done = base + len(chunk)
            emit(audio_done, audio_total, PHASE_AUDIO)
    return {"decks": decks, "failures": failures, "archive": archive_result}
