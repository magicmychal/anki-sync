"""Language Skill Up Sync — the sync options dialog (anki-audio-speed).

Shown by __init__.run_with_ui() before the background sync starts. Stock Qt
widgets and Anki's native palette only — the stitch mock-ups
(docs/sdlc/2026-11-30-anki-audio-speed/design/) define structure, copy and
states, not colors. The dialog sizes itself to its content (setMinimumWidth +
adjustSize on every show/hide), so nothing (banner, speed options, buttons)
is ever clipped without manually stretching the window.

Returns {"overwrite": bool, "speed": 0.8|1.0|1.2, "regenerate": bool} on accept,
None on cancel. "Play sample" fetches /api/anki-sync/preview?speed=… in the
background and plays the mp3 through Anki's own av_player with a caller key,
so stopping the preview never touches card audio. A timer watches the player
and switches the button back from "Stop" to "Play sample" once the sample has
finished playing.

Importable without Anki (tests): like __init__.py, all aqt imports are guarded.
"""

try:
    from aqt import mw
    from aqt.qt import (
        QCheckBox,
        QDialog,
        QDialogButtonBox,
        QGroupBox,
        QHBoxLayout,
        QLabel,
        QPushButton,
        QRadioButton,
        QTimer,
        QVBoxLayout,
        QWidget,
    )
    from aqt.sound import av_player
    from aqt.utils import showInfo
    from anki.utils import namedtmp

    QT_AVAILABLE = True
except ModuleNotFoundError:
    mw = None
    QT_AVAILABLE = False

try:
    from . import sync
except ImportError:
    import sync

PREVIEW_CALLER = "lls-sync-preview"

INTRO = "Choose what this sync should do. Cards already in Anki are never deleted."
HELP_SPEED = (
    'Use a different speed for the audio created in this sync. Existing cards '
    'keep their current audio unless you also tick "Regenerate all audio".'
)
HELP_REGEN = (
    "Replace the audio of every card, not only new ones. "
    "This re-creates all audio on the server and takes longer."
)
NOT_CONFIGURED = (
    "No access token configured. Generate a token in the app under "
    "Settings \u2192 Anki Sync, then paste it into this add-on's config: "
    "Tools \u2192 Add-ons \u2192 Language Skill Up Sync \u2192 Config."
)
SAMPLE_CAPTION = "Sample sentence in your target language"


def _play_preview_file(path):
    """Play an mp3 through Anki's own player, tracked by a caller key so the
    dialog can stop exactly its own playback. Feature-detects across the
    2.1.50+ API surface (av_player.play_file_with_caller -> play_file ->
    legacy aqt.sound.play)."""
    if hasattr(av_player, "play_file_with_caller"):
        av_player.play_file_with_caller(path, PREVIEW_CALLER)
    elif hasattr(av_player, "play_file"):
        av_player.play_file(path)
    else:
        import aqt.sound as sound

        sound.play(path)


def _stop_preview():
    if hasattr(av_player, "stop_and_clear_queue_if_caller"):
        av_player.stop_and_clear_queue_if_caller(PREVIEW_CALLER)
    elif hasattr(av_player, "stop_and_clear_queue"):
        av_player.stop_and_clear_queue()


def _preview_is_playing():
    """Best-effort check whether the preview (PREVIEW_CALLER) is still playing.
    Modern AVPlayer tracks the caller of the current playback and clears it
    when playback ends; older builds only expose the underlying mpv player, so
    fall back to its idle state. Returns True when the state cannot be told
    (then the button simply stays in its stop state until clicked)."""
    if not QT_AVAILABLE:
        return False
    if hasattr(av_player, "current_caller"):
        return av_player.current_caller == PREVIEW_CALLER
    player = getattr(av_player, "current_player", None) or getattr(av_player, "_player", None)
    if player is not None:
        core = getattr(player, "core", player)
        is_playing = getattr(core, "is_playing", None)
        if callable(is_playing):
            return bool(is_playing())
        core_idle = getattr(core, "core_idle", None)
        if core_idle is not None:
            return not bool(core_idle)
    return True


if QT_AVAILABLE:

    class SyncOptionsDialog(QDialog):
        """The pre-sync options window. `configured` is False when serverUrl or
        token is missing — then the dialog shows the setup banner, disables the
        options and Start sync, and offers "Open add-on config"."""

        def __init__(self, server_url, token, configured, addon_version="", parent=None):
            super().__init__(parent or mw)
            self._server_url = server_url
            self._token = token
            self._addon_version = addon_version
            self._options = None
            self._preview_playing = False
            self._play_timer = None
            self.setWindowTitle("Sync with Language Skill Up")
            self.setMinimumWidth(520)

            root = QVBoxLayout(self)
            intro = QLabel(INTRO)
            intro.setWordWrap(True)
            root.addWidget(intro)

            self.banner = QLabel("")
            self.banner.setWordWrap(True)
            self.banner.hide()
            root.addWidget(self.banner)

            box = QGroupBox("Audio options")
            box_layout = QVBoxLayout(box)
            self.chk_overwrite = QCheckBox("Overwrite speed of speech")
            box_layout.addWidget(self.chk_overwrite)
            help_speed = QLabel(HELP_SPEED)
            help_speed.setWordWrap(True)
            help_speed.setIndent(24)
            box_layout.addWidget(help_speed)

            self.speed_box = QWidget()
            speed_layout = QVBoxLayout(self.speed_box)
            speed_layout.setContentsMargins(24, 0, 0, 0)
            self.radios = {}
            for key, label in (("slow", "Slow (0.8\u00d7)"), ("normal", "Normal (1.0\u00d7)"), ("fast", "Fast (1.2\u00d7)")):
                r = QRadioButton(label)
                self.radios[key] = r
                speed_layout.addWidget(r)
            self.radios["normal"].setChecked(True)
            preview_row = QHBoxLayout()
            self.play_btn = QPushButton("Play sample")
            preview_row.addWidget(self.play_btn)
            self.sample_lbl = QLabel(SAMPLE_CAPTION)
            self.sample_lbl.setWordWrap(True)
            preview_row.addWidget(self.sample_lbl, 1)
            speed_layout.addLayout(preview_row)
            self.speed_box.hide()
            box_layout.addWidget(self.speed_box)

            self.chk_regen = QCheckBox("Regenerate all audio")
            box_layout.addWidget(self.chk_regen)
            help_regen = QLabel(HELP_REGEN)
            help_regen.setWordWrap(True)
            help_regen.setIndent(24)
            box_layout.addWidget(help_regen)
            self.options_group = box
            root.addWidget(box)

            buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
            self.start_btn = buttons.button(QDialogButtonBox.StandardButton.Ok)
            self.start_btn.setText("Start sync")
            self.config_btn = buttons.addButton("Open add-on config", QDialogButtonBox.ButtonRole.ActionRole)
            self.config_btn.hide()
            buttons.accepted.connect(self.accept)
            buttons.rejected.connect(self.reject)
            self.config_btn.clicked.connect(self._open_config)
            root.addWidget(buttons)

            self.chk_overwrite.toggled.connect(self._on_overwrite_toggled)
            self.play_btn.clicked.connect(self._on_play_clicked)

            if not configured:
                self._show_banner(NOT_CONFIGURED)
                self.options_group.setEnabled(False)
                self.start_btn.setEnabled(False)
                self.config_btn.show()
            self.adjustSize()

        def _on_overwrite_toggled(self, checked):
            self.speed_box.setVisible(checked)
            self.adjustSize()  # never clip the revealed options

        def _show_banner(self, text):
            self.banner.setText(text)
            self.banner.show()
            self.adjustSize()

        def _open_config(self):
            try:
                from aqt.addons import AddonsDialog

                AddonsDialog(mw).exec()
            except Exception:
                showInfo(
                    "Open Tools \u2192 Add-ons \u2192 Language Skill Up Sync \u2192 Config "
                    "and paste the token there."
                )

        def selected_speed(self):
            for key, r in self.radios.items():
                if r.isChecked():
                    return sync.SPEED_PRESETS[key]
            return sync.SPEED_PRESETS["normal"]

        def options(self):
            return self._options

        def accept(self):
            self._stop_preview_playback()
            self._options = {
                "overwrite": self.chk_overwrite.isChecked(),
                "speed": self.selected_speed(),
                "regenerate": self.chk_regen.isChecked(),
            }
            super().accept()

        def reject(self):
            self._stop_preview_playback()
            self._options = None
            super().reject()

        def _stop_preview_playback(self):
            self._preview_playing = False
            self._stop_play_timer()
            _stop_preview()
            self.play_btn.setText("Play sample")
            self.play_btn.setEnabled(True)

        def _start_play_timer(self):
            # Poll the player so the button returns to "Play sample" when the
            # preview finishes on its own (av_player clears the caller then).
            self._stop_play_timer()
            self._play_timer = QTimer(self)
            self._play_timer.setInterval(250)
            self._play_timer.timeout.connect(self._on_play_timer)
            self._play_timer.start()

        def _stop_play_timer(self):
            if self._play_timer is not None:
                self._play_timer.stop()
                self._play_timer = None

        def _on_play_timer(self):
            if self._preview_playing and not _preview_is_playing():
                self._stop_play_timer()
                self._preview_playing = False
                self.play_btn.setText("Play sample")
                self.play_btn.setEnabled(True)

        def _on_play_clicked(self):
            if self._preview_playing:
                self._stop_preview_playback()
                return
            speed = self.selected_speed()
            self.play_btn.setEnabled(False)
            self.play_btn.setText("Fetching\u2026")

            def work():
                return sync.fetch_preview(
                    self._server_url, self._token, speed,
                    addon_version=self._addon_version or None,
                )

            def on_done(future):
                mw.taskman.run_on_main(lambda: self._on_preview_done(future, speed))

            mw.taskman.run_in_background(work, on_done, uses_collection=False)

        def _on_preview_done(self, future, speed):
            exc = future.exception()
            if exc is not None:
                msg = str(exc)
                if isinstance(exc, (sync.TokenInvalidError, sync.AddonOutdatedError)):
                    self._show_banner(msg)
                elif "does not offer audio preview" in msg:
                    self._show_banner("This server does not offer audio preview yet \u2014 update the app server.")
                    self.play_btn.setEnabled(False)
                else:
                    self._show_banner(
                        "Could not reach the server \u2014 you may be offline. "
                        "The sample cannot be played right now, but you can still start the sync."
                    )
                self.play_btn.setText("Play sample")
                if "does not offer" not in msg:
                    self.play_btn.setEnabled(True)
                return
            data = future.result()
            path = namedtmp("lls-preview.mp3")
            with open(path, "wb") as f:
                f.write(data)
            _play_preview_file(path)
            self._preview_playing = True
            self.play_btn.setText("Stop")
            self.play_btn.setEnabled(True)
            self._start_play_timer()
