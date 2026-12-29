"""GTK4 control window for the rsvp bridge: pause, seek, wpm, voice, volume."""
import bisect
import threading
import time

from .client import BridgeClient, systemctl
from .text import pivot_index

WPM_MIN, WPM_MAX = 120, 900
PAUSE_MAX_MS = 1000
POLL_MS = 300
TICK_MS = 16
DISPLAY_DELAY_MS = 15.0
ECHO_HOLD_S = 1.0
SIDE_CHARS = 16

CSS = ".pivot { color: #c0392b; }"


def current_word(tokens: list, elapsed_ms: float) -> str:
    """Token whose start time is the latest at or before elapsed_ms."""
    times = [t for _, t in tokens]
    idx = max(0, min(len(tokens) - 1, bisect.bisect_right(times, elapsed_ms) - 1))
    return tokens[idx][0]


def _import_gtk():
    import gi

    gi.require_version("Gtk", "4.0")
    gi.require_version("Gdk", "4.0")
    from gi.repository import Gdk, GLib, Gtk
    return Gtk, GLib, Gdk


class Slider:
    """Icon/label, scale and value readout wired to a callback.

    Server echoes are ignored while the user is dragging or for a short hold
    after a local change, so the scale never snaps back mid-drag.
    """

    def __init__(self, Gtk, name: str | None, lo: int, hi: int, step: int, on_change,
                 suffix: str = "", trailing=None, icon_name: str | None = None):
        self._on_change = on_change
        self._syncing = False
        self._hold_until = 0.0
        self._suffix = suffix
        self.box = Gtk.Box(spacing=8)
        if icon_name:
            self.box.append(Gtk.Image.new_from_icon_name(icon_name))
        elif name:
            self.box.append(Gtk.Label(label=name))
        self.scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, lo, hi, step)
        self.scale.set_hexpand(True)
        self.scale.set_draw_value(False)
        self.scale.connect("value-changed", self._changed)
        self.value_label = Gtk.Label(label=f"{lo}{suffix}")
        self.value_label.set_width_chars(4)
        self.box.append(self.scale)
        self.box.append(self.value_label)
        if trailing is not None:
            self.box.append(trailing)

    @property
    def value(self) -> int:
        return int(round(self.scale.get_value()))

    def _changed(self, scale):
        if self._syncing:
            return
        value = int(round(scale.get_value()))
        self._show(value)
        self._hold_until = time.monotonic() + ECHO_HOLD_S
        self._on_change(value)

    def set(self, value: int):
        if time.monotonic() < self._hold_until or self.value == value:
            return
        self._syncing = True
        try:
            self.scale.set_value(value)
            self._show(value)
        finally:
            self._syncing = False

    def _show(self, value: int) -> None:
        self.value_label.set_text(f"{value}{self._suffix}")


class ControlWindow:
    """Polls the bridge and reflects state; controls push commands back to it."""

    def __init__(self, app, client: BridgeClient | None = None):
        Gtk, GLib, Gdk = _import_gtk()
        self._Gtk = Gtk
        self._GLib = GLib
        self._Gdk = Gdk
        self.client = client or BridgeClient()
        self._paused = False
        self._reachable = False
        self._voice_ids: list[str] = []
        self._voice_hold_until = 0.0
        self._polling = False
        self._timer = 0
        self._tick_timer = 0
        self._tokens: list | None = None
        self._duration = 0.0
        self._elapsed_base = 0.0
        self._stamp = 0.0
        self._playing = False
        self._loading = None
        self._synthesizing = False
        self._busy = False
        self._unmuted_volume = 1.0
        self._muted = False

        self.window = Gtk.ApplicationWindow(application=app, title="RSVP Reader")
        self.window.set_default_size(460, 0)
        self.window.connect("close-request", self._on_close)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                      margin_top=16, margin_bottom=16, margin_start=16, margin_end=16)
        self.window.set_child(box)
        self._build_status(box)
        self._build_word(box)
        self.progress = Gtk.ProgressBar()
        box.append(self.progress)
        self._build_transport(box)
        self._build_controls(box)

        key = Gtk.EventControllerKey()
        key.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        key.connect("key-pressed", self._on_key)
        self.window.add_controller(key)

    def _build_status(self, box):
        Gtk = self._Gtk
        row = Gtk.Box(spacing=8)
        self.spinner = Gtk.Spinner()
        self.spinner.set_size_request(16, 16)
        row.append(self.spinner)
        self.status = Gtk.Label(label="not connected", xalign=0)
        self.status.add_css_class("dim-label")
        row.append(self.status)
        box.append(row)

    def _set_busy(self, busy: bool) -> None:
        if busy == self._busy:
            return
        self._busy = busy
        if busy:
            self.spinner.start()
        else:
            self.spinner.stop()

    def _build_word(self, box):
        Gtk = self._Gtk
        row = Gtk.Box(spacing=0)
        row.set_halign(Gtk.Align.CENTER)
        row.set_margin_top(8)
        row.set_margin_bottom(8)
        self._left = Gtk.Label(label="", xalign=1.0)
        self._left.set_width_chars(SIDE_CHARS)
        self._left.set_ellipsize(3)
        self._pivot = Gtk.Label(label="", xalign=0.5)
        self._pivot.set_width_chars(1)
        self._right = Gtk.Label(label="", xalign=0.0)
        self._right.set_width_chars(SIDE_CHARS)
        self._right.set_ellipsize(3)
        for label in (self._left, self._pivot, self._right):
            label.add_css_class("title-1")
        self._pivot.add_css_class("pivot")
        for label in (self._left, self._pivot, self._right):
            row.append(label)
        box.append(row)

    def _build_transport(self, box):
        Gtk = self._Gtk
        row = Gtk.Box(spacing=8)
        row.set_halign(Gtk.Align.CENTER)
        self.prev_sentence = self._icon_button("media-skip-backward-symbolic", "Previous sentence (p)",
                                               lambda: self._seek("prev"))
        self.toggle = self._icon_button("media-playback-pause-symbolic", "Pause (space)", self._toggle)
        self.stop = self._icon_button("media-playback-stop-symbolic", "Stop",
                                      lambda: self._send("/stop"))
        self.restart_utt = self._icon_button("media-skip-forward-symbolic", "Restart utterance (r)",
                                             lambda: self._send("/seek", {"index": 0}))
        self.next_sentence = self._icon_button("media-seek-forward-symbolic", "Next sentence (n)",
                                               lambda: self._seek("next"))
        self.restart = self._icon_button("view-refresh-symbolic", "Restart bridge",
                                         lambda: self._queue(systemctl, "restart"))
        for button in (self.prev_sentence, self.toggle, self.stop, self.restart_utt,
                       self.next_sentence, self.restart):
            row.append(button)
        box.append(row)

    def _build_controls(self, box):
        Gtk = self._Gtk
        self.wpm = Slider(Gtk, "WPM", WPM_MIN, WPM_MAX, 10, self._set_wpm)
        box.append(self.wpm.box)
        self.pause = Slider(Gtk, "Pause", 0, PAUSE_MAX_MS, 25, self._set_pause, suffix=" ms")
        box.append(self.pause.box)
        self.mute = self._icon_button("audio-volume-muted-symbolic", "Mute (m)", self._toggle_mute)
        self.volume = Slider(Gtk, None, 0, 100, 5, self._set_volume, suffix="%",
                             trailing=self.mute, icon_name="audio-volume-high-symbolic")
        box.append(self.volume.box)
        voice_row = Gtk.Box(spacing=8)
        voice_row.append(Gtk.Label(label="Voice"))
        self.voice = Gtk.DropDown.new_from_strings(["—"])
        self.voice.set_hexpand(True)
        self.voice.connect("notify::selected", self._on_voice)
        voice_row.append(self.voice)
        box.append(voice_row)

    def _icon_button(self, icon_name: str, tooltip: str, on_click):
        button = self._Gtk.Button.new_from_icon_name(icon_name)
        button.set_tooltip_text(tooltip)
        button.connect("clicked", lambda *_: on_click())
        return button

    # -- commands ---------------------------------------------------------

    def _toggle(self):
        self._send("/resume" if self._paused else "/pause")

    def _seek(self, direction: str):
        self._send("/seek", {"direction": direction})

    def _send(self, path: str, payload: dict | None = None):
        def post():
            self.client.post(path, payload)
            self._refresh()
        self._queue(post)

    def _set_wpm(self, wpm: int):
        self._send("/config", {"wpm": int(wpm)})

    def _set_pause(self, ms: int):
        self._send("/config", {"pause_ms": int(ms)})

    def _set_volume(self, pct: int):
        if pct > 0:
            self._unmuted_volume = pct / 100.0
            self._muted = False
        self._send("/config", {"volume": round(pct / 100.0, 2)})

    def _toggle_mute(self):
        self._muted = not self._muted
        icon = "audio-volume-muted-symbolic" if self._muted else "audio-volume-high-symbolic"
        self.mute.set_icon_name(icon)
        self._send("/config", {"volume": 0.0 if self._muted else round(self._unmuted_volume, 2)})

    def _on_voice(self, dropdown, _param):
        if time.monotonic() < self._voice_hold_until:
            return
        idx = dropdown.get_selected()
        if 0 <= idx < len(self._voice_ids):
            self._voice_hold_until = time.monotonic() + ECHO_HOLD_S
            self._send("/config", {"voice": self._voice_ids[idx]})

    def _on_key(self, _controller, keyval, _keycode, _state):
        name = self._Gdk.keyval_name(keyval) or ""
        actions = {
            "space": self._toggle,
            "p": lambda: self._seek("prev"),
            "n": lambda: self._seek("next"),
            "r": lambda: self._send("/seek", {"index": 0}),
            "m": self._toggle_mute,
        }
        action = actions.get(name.lower())
        if action is None:
            return False
        action()
        return True

    def _queue(self, fn, *args):
        threading.Thread(target=fn, args=args, daemon=True).start()

    # -- polling ----------------------------------------------------------

    def _refresh(self):
        self._GLib.idle_add(self._poll_async)

    def _poll(self) -> bool:
        self._poll_async()
        return True

    def _poll_async(self) -> bool:
        if self._polling:
            return False
        self._polling = True
        self._queue(self._fetch_state)
        return False

    def _fetch_state(self):
        state = self.client.state()
        voices = self.client.voices() if not self._voice_ids else None
        self._GLib.idle_add(self._apply_remote, state, voices)

    def _apply_remote(self, state, voices):
        self._polling = False
        if state is None:
            self._set_online(False)
            return False
        self._set_online(True)
        if voices:
            self._install_voices(voices)
        self._apply_state(state)
        return False

    def _set_online(self, online: bool):
        if online == self._reachable:
            return
        self._reachable = online
        if not online:
            self._set_busy(False)
            self.status.set_text("bridge not running")
            self._render_word(None)
            self.progress.set_fraction(0.0)
            self.toggle.set_sensitive(False)
            self.stop.set_sensitive(False)

    def _install_voices(self, info: dict):
        self._voice_ids = [v["id"] for v in info.get("voices", [])]
        labels = [v["label"] for v in info.get("voices", [])]
        self._voice_hold_until = time.monotonic() + ECHO_HOLD_S
        self.voice.set_model(self._Gtk.StringList.new(labels or ["—"]))
        current = info.get("current")
        if current in self._voice_ids:
            self.voice.set_selected(self._voice_ids.index(current))

    def _apply_state(self, state: dict):
        self._paused = bool(state.get("paused"))
        pending = int(state.get("pending") or 0)
        wpm = int(state.get("wpm") or 300)
        self._tokens = state.get("tokens")
        self._duration = float(state.get("duration_ms") or 0.0)
        self._elapsed_base = float(state.get("elapsed_ms") or 0.0)
        self._stamp = float(state.get("stamp") or time.monotonic())
        self._playing = bool(state.get("playing"))
        self._loading = state.get("loading")
        self._synthesizing = bool(state.get("synthesizing"))
        self._set_busy(bool(self._loading) or self._synthesizing)
        self.status.set_text(self._status_text(wpm, pending))
        self._tick()
        self.toggle.set_icon_name("media-playback-start-symbolic" if self._paused
                                  else "media-playback-pause-symbolic")
        self.toggle.set_sensitive(True)
        self.stop.set_sensitive(pending > 0 or bool(self._tokens))
        self.wpm.set(wpm)
        self.pause.set(int(state.get("pause_ms") or 0))
        self.volume.set(round(float(state.get("volume") if state.get("volume") is not None else 1.0) * 100))
        self._sync_voice(state.get("voice"))

    def _status_text(self, wpm: int, pending: int) -> str:
        if self._loading:
            return f"loading voice · {pending} queued"
        if self._paused:
            return f"paused · {wpm} wpm · {pending} queued"
        if self._synthesizing:
            return f"preparing · {wpm} wpm · {pending} queued"
        if self._tokens:
            return f"speaking · {wpm} wpm · {pending} queued"
        return f"idle · {wpm} wpm · {pending} queued"

    def _sync_voice(self, voice: str | None) -> None:
        if voice not in self._voice_ids or time.monotonic() < self._voice_hold_until:
            return
        idx = self._voice_ids.index(voice)
        if self.voice.get_selected() != idx:
            self._voice_hold_until = time.monotonic() + ECHO_HOLD_S
            self.voice.set_selected(idx)

    def _tick(self) -> bool:
        """Advance the displayed word on the local clock between /state polls."""
        tokens = self._tokens
        if not tokens:
            self._render_word(None)
            self.progress.set_fraction(0.0)
            return True
        elapsed = self._elapsed_base
        if self._playing and not self._paused:
            elapsed += (time.monotonic() - self._stamp) * 1000.0
        elapsed += DISPLAY_DELAY_MS
        if self._playing and self._duration > 0 and elapsed >= self._duration:
            self._render_word(None)
            self.progress.set_fraction(1.0)
            return True
        self._render_word(current_word(tokens, elapsed))
        if self._duration > 0:
            self.progress.set_fraction(min(1.0, elapsed / self._duration))
        return True

    def _render_word(self, word: str | None):
        """Pivot letter stays at a fixed x; the rest of the word grows left/right."""
        if not word:
            for label in (self._left, self._pivot, self._right):
                label.set_text("")
            return
        idx = pivot_index(word)
        self._left.set_text(word[:idx])
        self._pivot.set_text(word[idx:idx + 1])
        self._right.set_text(word[idx + 1:])

    # -- lifecycle --------------------------------------------------------

    def _on_close(self, *_args):
        for name in ("_timer", "_tick_timer"):
            timer = getattr(self, name)
            if timer:
                self._GLib.source_remove(timer)
                setattr(self, name, 0)
        return False

    def present(self):
        self.window.present()
        self._poll_async()
        if not self._timer:
            self._timer = self._GLib.timeout_add(POLL_MS, self._poll)
        if not self._tick_timer:
            self._tick_timer = self._GLib.timeout_add(TICK_MS, self._tick)


def _install_css():
    import gi
    gi.require_version("Gdk", "4.0")
    from gi.repository import Gdk, Gtk
    display = Gdk.Display.get_default()
    if display is None:
        return
    provider = Gtk.CssProvider()
    provider.load_from_string(CSS)
    Gtk.StyleContext.add_provider_for_display(display, provider,
                                              Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)


def main(_argv=None) -> int:
    Gtk, _, _ = _import_gtk()
    app = Gtk.Application(application_id="com.tompamon.rsvp.control")
    _install_css()
    app.connect("activate", lambda a: ControlWindow(a).present())
    return app.run(None) or 0


if __name__ == "__main__":
    raise SystemExit(main())
