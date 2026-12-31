"""genau.academy Sync — Anki add-on (anki-addon-sync).

Adds a "Sync with genau.academy" item to Anki's Tools menu. On click it
pulls the user's global glossary from the app server with the bearer token
from the add-on config (Tools → Add-ons → genau.academy Sync → Config →
token) and writes the notes into the collection natively. English-only UI.
Requires Anki 2.1.50+ (modern mw.col API). Minimum version pinned in
manifest.json.
"""

import html

try:
    from aqt import mw
    from aqt.qt import QAction, QDialog, QProgressDialog
    from aqt.utils import showInfo, showWarning
except ModuleNotFoundError:
    # Imported outside Anki (e.g. pytest imports this package when collecting
    # anki-addon/tests) — the sync core in sync.py stays importable; no UI.
    mw = None

try:
    from . import sync
    from . import dialog
except ImportError:
    # __init__.py imported outside its package context (test collection);
    # run_with_ui() below is never called there.
    sync = None
    dialog = None

MENU_LABEL = "Sync with genau.academy"
PROGRESS_LABEL = "Syncing with genau.academy…"


def addon_version():
    """This add-on's own version, read from the packaged manifest.json
    (human_version — the single source, also served by the app as the "latest"
    version). Uses the add-on manager's meta when available, with a fallback
    to reading the manifest.json bundled next to this file."""
    if mw is not None:
        try:
            meta = mw.addonManager.addon_meta(__name__)
            v = getattr(meta, "human_version", None)
            if v is None and isinstance(meta, dict):
                v = meta.get("human_version")
            if v:
                return str(v)
        except Exception:
            pass
    try:
        import json
        import os

        with open(os.path.join(os.path.dirname(__file__), "manifest.json"), encoding="utf-8") as f:
            return str(json.load(f).get("human_version") or "")
    except Exception:
        return ""


def _progress_callback(label):
    """A sync-core on_progress(done, total, phase_label) that drives Anki's
    progress dialog.

    mw.progress.update() is main-thread only, and the sync runs on a
    background task, so each update is marshalled with taskman.run_on_main.
    A total of None keeps the bar indeterminate (until the server reports it).
    `phase_label` (anki-addon-sync-sets: sync_all passes the deck being
    downloaded/written) overrides the default label when given.
    """

    def cb(done, total, phase_label=None):
        def update():
            suffix = " (%d/%d)" % (done, total) if total else ""
            # F-1 (CWE-79): phase_label embeds a server-provided deck name.
            # Qt labels use AutoText which renders HTML — escape before display.
            safe_label = html.escape(phase_label or label, quote=False)
            mw.progress.update(value=done, max=total or 0, label=safe_label + suffix)

        mw.taskman.run_on_main(update)

    return cb


def run_with_ui():
    config = mw.addonManager.getConfig(__name__) or {}
    server_url = (config.get("serverUrl") or "").strip()
    token = (config.get("token") or "").strip()
    dev_mode = bool(config.get("devMode"))

    # Security: enforce HTTPS before any token leaves the machine.
    try:
        server_url = sync.validate_server_url(server_url, dev_mode=dev_mode)
    except sync.InsecureURLError as e:
        showWarning("Sync failed: %s" % e)
        return

    # anki-audio-speed: the sync options dialog opens first (its not-configured
    # state replaces the old showWarning early-returns); the sync starts only
    # from its "Start sync" button.
    dlg = dialog.SyncOptionsDialog(
        server_url=server_url,
        token=token,
        configured=bool(server_url and token),
        addon_version=addon_version(),
    )
    # QDialog.DialogCode.Accepted: the unscoped QDialog.Accepted was removed
    # in PyQt 6.11 (Anki 26.09+); the scoped enum works on PyQt5 and PyQt6.
    if dlg.exec() != QDialog.DialogCode.Accepted:
        return
    options = dlg.options()
    if options is None:
        return
    # anki-audio-speed: the dialog's choices drive the per-sync pull params
    # (?speed= / ?force=1) and whether already-present cards' audio is replaced.
    speed = options["speed"] if options["overwrite"] else None
    force = bool(options["regenerate"])
    regenerate = bool(options["regenerate"])

    # anki-sync-tts-mistral: manual determinate progress dialog.
    # mw.taskman.with_progress starts the dialog with max=0 (indeterminate
    # busy indicator) and Qt does not reliably switch to a determinate bar
    # when setMaximum() is called later. Instead we fetch all deck counts
    # upfront (fast ?count_only=1 pulls, no TTS), create a QProgressDialog
    # with the known grand total, and map per-deck progress to overall 0-100%.
    progress_dialog = None

    def create_dialog(total, label):
        nonlocal progress_dialog
        def create():
            nonlocal progress_dialog
            if progress_dialog is not None:
                progress_dialog.close()
            progress_dialog = QProgressDialog(label, None, 0, max(total, 1), mw)
            progress_dialog.setWindowTitle("Sync with genau.academy")
            progress_dialog.setCancelButton(None)
            progress_dialog.setMinimumDuration(0)
            progress_dialog.setValue(0)
            progress_dialog.show()
        mw.taskman.run_on_main(create)

    def update_dialog(done, total, label):
        def update():
            if progress_dialog is not None:
                progress_dialog.setMaximum(max(total, 1))
                progress_dialog.setValue(min(done, total))
                suffix = " — %d/%d %s" % (done, total, sync._progress_unit(label)) if total else ""
                # F-1 (CWE-79): label embeds a server-provided deck name.
                # QProgressDialog's label is a QLabel (AutoText renders HTML) — escape.
                safe_label = html.escape(label or PROGRESS_LABEL, quote=False)
                progress_dialog.setLabelText(safe_label + suffix)
        mw.taskman.run_on_main(update)

    def close_dialog():
        def close():
            nonlocal progress_dialog
            if progress_dialog is not None:
                progress_dialog.close()
                progress_dialog = None
        mw.taskman.run_on_main(close)

    def task():
        # Counts are still fetched upfront (fast ?count_only=1 pulls, no TTS): they
        # give the bar an exact total from the first moment and let sync_all report
        # both phases cumulatively. sync_all itself is the two-phase run — every
        # note first, then the audio for the notes that still need it — and it
        # emits (done, total, label) already scaled for the dialog, so no
        # ProgressTracker wrapping is needed here.
        ver = addon_version()
        deck_totals = None
        grand_total = 0
        try:
            sets = sync.pull_sets(server_url, token, addon_version=ver) or []
        except (sync.TokenInvalidError, sync.TokenExpiredError):
            raise
        except sync.SyncError:
            sets = []
        try:
            global_count = sync.pull_count(server_url, token, addon_version=ver)
        except (sync.TokenInvalidError, sync.TokenExpiredError):
            raise
        except sync.SyncError:
            global_count = None

        if global_count is not None:
            deck_totals = [("glossary", global_count)]
            for s in sets:
                name = sync.short_deck_name(s.get("deck") or s.get("name") or s.get("id") or "set")
                deck_totals.append((name, s.get("wordCount", 0)))
            grand_total = sum(t for _, t in deck_totals)
        # Without counts (old server) the bar starts indeterminate and becomes
        # determinate on the first progress callback, which carries a real total.
        create_dialog(grand_total, "Preparing sync…")

        return sync.sync_all(
            mw.col, server_url, token,
            on_progress=update_dialog,
            addon_version=ver,
            speed=speed, force=force, regenerate_audio=regenerate,
            deck_totals=deck_totals,
        )

    def on_done(future):
        close_dialog()
        exc = future.exception()
        if exc is not None:
            # TokenInvalid/TokenExpired/AddonOutdated already say exactly what
            # to do — show them as-is; everything else gets the generic frame.
            if isinstance(exc, (sync.TokenInvalidError, sync.TokenExpiredError, sync.AddonOutdatedError)):
                showWarning("%s" % exc)
            elif isinstance(exc, sync.SyncError):
                showWarning("Sync failed: %s" % exc)
            else:
                showWarning("Sync failed: %s" % exc)
            return
        showInfo(sync.result_message(future.result(), speed=speed))

    # Background task with manual progress dialog; collection access from the
    # task is serialized by the task manager.
    mw.taskman.run_in_background(task, on_done, uses_collection=True)


def on_menu_action():
    run_with_ui()


def setup_menu():
    action = QAction(MENU_LABEL, mw)
    action.triggered.connect(on_menu_action)
    mw.form.menuTools.addAction(action)


if mw is not None:
    setup_menu()
