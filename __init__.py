"""Language Skill Up Sync — Anki add-on (anki-addon-sync).

Adds a "Sync with Language Skill Up" item to Anki's Tools menu. On click it
pulls the user's global glossary from the app server with the bearer token
from the add-on config (Tools → Add-ons → Language Skill Up Sync → Config →
token) and writes the notes into the collection natively. English-only UI.
Requires Anki 2.1.50+ (modern mw.col API). Minimum version pinned in
manifest.json.
"""

try:
    from aqt import mw
    from aqt.qt import QAction, QDialog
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

MENU_LABEL = "Sync with Language Skill Up"
PROGRESS_LABEL = "Syncing with Language Skill Up…"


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
            mw.progress.update(value=done, max=total or 0, label=(phase_label or label) + suffix)

        mw.taskman.run_on_main(update)

    return cb


def run_with_ui():
    config = mw.addonManager.getConfig(__name__) or {}
    server_url = (config.get("serverUrl") or "").strip()
    token = (config.get("token") or "").strip()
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

    def task():
        # anki-addon-sync-sets: one sync now covers the global glossary (the
        # exact 1.1.0 pull) plus every sync-enabled personal set, each pulled
        # with ?set=<id> into its own sub-deck. The pull is paged so the
        # progress bar advances while the server synthesizes audio page by
        # page; each phase labels itself with the deck it works on. The
        # add-on's own version goes along so the app can show which version
        # each device runs (and when an update is available).
        return sync.sync_all(
            mw.col, server_url, token,
            on_progress=_progress_callback(PROGRESS_LABEL),
            addon_version=addon_version(),
            speed=speed, force=force, regenerate_audio=regenerate,
        )

    def on_done(future):
        exc = future.exception()
        if exc is not None:
            # TokenInvalid/AddonOutdated already say exactly what to do — show
            # them as-is; everything else gets the generic "Sync failed" frame.
            if isinstance(exc, (sync.TokenInvalidError, sync.AddonOutdatedError)):
                showWarning("%s" % exc)
            elif isinstance(exc, sync.SyncError):
                showWarning("Sync failed: %s" % exc)
            else:
                showWarning("Sync failed: %s" % exc)
            return
        showInfo(sync.result_message(future.result(), speed=speed))

    # Background task with Anki's native progress dialog; collection access
    # from the task is serialized by the task manager.
    mw.taskman.with_progress(task, on_done, label=PROGRESS_LABEL, immediate=True)


def on_menu_action():
    run_with_ui()


def setup_menu():
    action = QAction(MENU_LABEL, mw)
    action.triggered.connect(on_menu_action)
    mw.form.menuTools.addAction(action)


if mw is not None:
    setup_menu()
