"""GTK4 control window for the rsvp bridge: pause, seek, wpm, voice, volume."""
import bisect
import json
import subprocess
import threading
import time
import urllib.error
import urllib.request

from .text import pivot_index

DEFAULT_BRIDGE = "http://127.0.0.1:8766"
WPM_MIN, WPM_MAX = 120, 900
POLL_MS = 300
TICK_MS = 16
DISPLAY_DELAY_MS = 15.0
ECHO_HOLD_S = 1.0
SIDE_W = 100
SIDE_CHARS = 16


class BridgeClient:
    """Thin HTTP client for the local rsvp bridge."""

    def __init__(self, base: str = DEFAULT_BRIDGE, timeout: float = 1.0):
        self.base = base.rstrip("/")
        self.timeout = timeout

    def get(self, path: str) -> dict | None:
        req = urllib.request.Request(self.base + path)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return json.loads(resp.read())
        except (urllib.error.URLError, TimeoutError, ValueError):
            return None

    def post(self, path: str, payload: dict | None = None) -> dict | None:
        data = json.dumps(payload).encode() if payload is not None else b""
        req = urllib.request.Request(self.base + path, data=data, method="POST",
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                return json.loads(resp.read())
        except (urllib.error.URLError, TimeoutError, ValueError):
            return None

    def state(self) -> dict | None:
        return self.get("/state")

    def voices(self) -> dict | None:
        return self.get("/voices")


def systemctl(action: str) -> None:
    subprocess.run(["systemctl", "--user", action, "rsvp-serve"], check=False, timeout=10)


def _icon_button(Gtk, icon_name: str, tooltip: str, on_click):
    button = Gtk.Button.new_from_icon_name(icon_name)
    button.set_tooltip_text(tooltip)
    button.connect("clicked", lambda *_: on_click())
    return button


def current_word(tokens: list, elapsed_ms: float) -> str:
    """Token whose start time is the latest at or before elapsed_ms."""
    times = [t for _, t in tokens]
    idx = max(0, min(len(tokens) - 1, bisect.bisect_right(times, elapsed_ms) - 1))
    return tokens[idx][0]


def _import_gtk():
    import gi

    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk, GLib
    return Gtk, GLib


class Slider:
    """Label, scale and value readout wired to a callback.

    Server echoes are ignored while the user is dragging or for a short hold
    after a local change, so the scale never snaps back mid-drag.
    """

    def __init__(self, Gtk, name: str | None, lo: int, hi: int, step: int, on_change,
                 suffix: str = "", trailing=None, icon_name: str | None = None):
        self._on_change = on_change
        self._syncing = False
        self._hold_until = 0.0
        self.box = Gtk.Box(spacing=8)
        if icon_name:
            self.box.append(Gtk.Image.new_from_icon_name(icon_name))
        elif name:
            self.box.append(Gtk.Label(label=name))
        self.scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, lo, hi, step)
        self.scale.set_hexpand(True)
        self.scale.set_draw_value(False)
        self.value_label = Gtk.Label(label=f"{lo}{suffix}")
        self.value_label.set_width_chars(4)
        self.suffix = suffix
        self.scale.connect("value-changed", self._changed)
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
        self.value_label.set_text(f"{value}{self.suffix}")
        self._hold_until = time.monotonic() + ECHO_HOLD_S
        self._on_change(value)

    def set(self, value: int):
        if time.monotonic() < self._hold_until or self.value == value:
            return
        self._syncing = True
        try:
            self.scale.set_value(value)
            self.value_label.set_text(f"{value}{self.suffix}")
        finally:
            self._syncing = False


class ControlWindow:
    """Polls the bridge and reflects state; controls push config back to it."""

    def __init__(self, app, client: BridgeClient | None = None):
        Gtk, GLib = _import_gtk()
        self._Gtk = Gtk
        self._GLib = GLib
        self.client = client or BridgeClient()
        self._paused = False
        self._reachable = False
        self._voices_loaded = False
        self._voice_ids: list[str] = []
        self._voice_hold_until = 0.0
        self._polling = False
        self._timer = 0
        self._tick_timer = 0
        self._tokens: list | None = None
        self._duration = 0.0
        self._elapsed_base = 0.0
        self._stamp = 0.0
        self._unmuted_volume = 1.0
        self._muted = False

        self.window = Gtk.ApplicationWindow(application=app, title="RSVP Reader")
        self.window.set_default_size(460, 0)
        self.window.connect("close-request", self._on_close)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                      margin_top=16, margin_bottom=16, margin_start=16, margin_end=16)
        self.window.set_child(box)

        self.status = Gtk.Label(label="not connected", xalign=0)
        self.status.add_css_class("dim-label")
        box.append(self.status)

        word_row = Gtk.Box(spacing=0)
        word_row.set_hexpand(True)
        self._left = Gtk.Label(label="", xalign=1.0)
        self._left.set_size_request(SIDE_W, -1)
        self._left.set_hexpand(True)
        self._left.set_max_width_chars(SIDE_CHARS)
        self._left.set_ellipsize(3)
        self._pivot = Gtk.Label(label="", xalign=0.5)
        self._pivot.set_width_chars(1)
        self._right = Gtk.Label(label="", xalign=0.0)
        self._right.set_size_request(SIDE_W, -1)
        self._right.set_hexpand(True)
        self._right.set_max_width_chars(SIDE_CHARS)
        self._right.set_ellipsize(3)
        for label in (self._left, self._pivot, self._right):
            label.add_css_class("title-1")
        self._pivot.add_css_class("pivot")
        word_row.append(self._left)
        word_row.append(self._pivot)
        word_row.append(self._right)
        word_row.set_margin_top(8)
        word_row.set_margin_bottom(8)
        box.append(word_row)

        self.progress = Gtk.ProgressBar()
        box.append(self.progress)

        buttons = Gtk.Box(spacing=8)
        buttons.set_halign(Gtk.Align.CENTER)
        self.prev_sentence = _icon_button(Gtk, "media-skip-backward-symbolic", "Previous sentence (p)",
                                          lambda: self._seek("prev"))
        self.toggle = _icon_button(Gtk, "media-playback-pause-symbolic", "Pause (space)", self._toggle)
        self.stop = _icon_button(Gtk, "media-playback-stop-symbolic", "Stop",
                                 lambda: self._queue(self._post, "/stop"))
        self.restart_utt = _icon_button(Gtk, "media-skip-forward-symbolic", "Restart utterance (r)",
                                        self._restart_utterance)
        self.next_sentence = _icon_button(Gtk, "media-seek-forward-symbolic", "Next sentence (n)",
                                          lambda: self._seek("next"))
        self.restart = _icon_button(Gtk, "view-refresh-symbolic", "Restart bridge", 
                                    lambda: self._queue(self._systemctl, "restart"))
        for button in (self.prev_sentence, self.toggle, self.stop, self.restart_utt,
                       self.next_sentence, self.restart):
            buttons.append(button)
        box.append(buttons)

        key = Gtk.EventControllerKey()
        key.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        key.connect("key-pressed", self._on_key)
        self.window.add_controller(key)

        self.wpm = Slider(Gtk, "WPM", WPM_MIN, WPM_MAX, 10, self._set_wpm)
        box.append(self.wpm.box)
        self.mute = _icon_button(Gtk, "audio-volume-muted-symbolic", "Mute (m)", self._toggle_mute)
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

    def _set_wpm(self, wpm: int):
        self._queue(self._send_config, {"wpm": int(wpm)})

    def _set_volume(self, pct: int):
        if pct > 0:
            self._unmuted_volume = pct / 100.0
            self._muted = False
        self._queue(self._send_config, {"volume": round(pct / 100.0, 2)})

    def _toggle_mute(self):
        if self._muted:
            self._muted = False
            self.mute.set_icon_name("audio-volume-muted-symbolic")
            self._queue(self._send_config, {"volume": round(self._unmuted_volume, 2)})
        else:
            self._muted = True
            self.mute.set_icon_name("audio-volume-high-symbolic")
            self._queue(self._send_config, {"volume": 0.0})

    def _restart_utterance(self):
        self._queue(self._post_payload, "/seek", {"index": 0})

    def _on_key(self, _controller, keyval, _keycode, _state):
        from gi.repository import Gdk
        name = Gdk.keyval_name(keyval) or ""
        if name == "space":
            self._toggle()
            return True
        action = {"p": self.prev_sentence, "n": self.next_sentence,
                  "r": self.restart_utt, "m": self.mute}.get(name.lower())
        if action is not None:
            action.emit("clicked")
            return True
        return False

    def _toggle(self):
        self._queue(self._post, "/resume" if self._paused else "/pause")

    def _seek(self, direction: str):
        self._queue(self._post_payload, "/seek", {"direction": direction})

    def _on_voice(self, dropdown, _param):
        if time.monotonic() < self._voice_hold_until:
            return
        idx = dropdown.get_selected()
        if 0 <= idx < len(self._voice_ids):
            self._voice_hold_until = time.monotonic() + ECHO_HOLD_S
            self._queue(self._send_config, {"voice": self._voice_ids[idx]})

    def _queue(self, fn, *args):
        threading.Thread(target=fn, args=args, daemon=True).start()

    def _post(self, path: str):
        self.client.post(path)
        self._refresh()

    def _post_payload(self, path: str, payload: dict):
        self.client.post(path, payload)
        self._refresh()

    def _send_config(self, payload: dict):
        self.client.post("/config", payload)
        self._refresh()

    def _systemctl(self, action: str):
        systemctl(action)
        self._refresh()

    def _refresh(self):
        self._GLib.idle_add(self._poll_async)

    def _poll_async(self) -> bool:
        """Fetch state off the GTK thread and apply it on the main loop."""
        if self._polling:
            return False
        self._polling = True

        def work():
            state = self.client.state()
            voices = self.client.voices() if not self._voices_loaded else None
            self._GLib.idle_add(self._apply_remote, state, voices)

        threading.Thread(target=work, daemon=True).start()
        return False

    def _apply_remote(self, state, voices):
        self._polling = False
        if state is None:
            if self._reachable:
                self._reachable = False
                self._apply_offline()
            return False
        if not self._reachable:
            self._reachable = True
        if voices and not self._voices_loaded:
            self._install_voices(voices)
        self._apply_state(state)
        return False

    def _install_voices(self, info: dict):
        self._voice_ids = [v["id"] for v in info.get("voices", [])]
        labels = [v["label"] for v in info.get("voices", [])]
        self._voice_hold_until = time.monotonic() + ECHO_HOLD_S
        self.voice.set_model(self._Gtk.StringList.new(labels or ["—"]))
        current = info.get("current")
        if current in self._voice_ids:
            self.voice.set_selected(self._voice_ids.index(current))
        self._voices_loaded = True

    def _poll(self) -> bool:
        self._poll_async()
        return True

    def _apply_offline(self):
        self.status.set_text("bridge not running")
        self._render_word(None)
        self.progress.set_fraction(0.0)
        self.toggle.set_sensitive(False)
        self.stop.set_sensitive(False)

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

    def _apply_state(self, state: dict):
        self._paused = bool(state.get("paused"))
        pending = int(state.get("pending") or 0)
        wpm = int(state.get("wpm") or 300)
        volume = float(state.get("volume") if state.get("volume") is not None else 1.0)

        self._tokens = state.get("tokens")
        self._duration = float(state.get("duration_ms") or 0.0)
        self._elapsed_base = float(state.get("elapsed_ms") or 0.0)
        self._stamp = float(state.get("stamp") or time.monotonic())
        if self._paused:
            self.status.set_text(f"paused · {wpm} wpm · {pending} queued")
        elif self._tokens:
            self.status.set_text(f"speaking · {wpm} wpm · {pending} queued")
        else:
            self.status.set_text(f"idle · {wpm} wpm · {pending} queued")
        self._tick()
        self.toggle.set_icon_name("media-playback-start-symbolic" if self._paused
                                  else "media-playback-pause-symbolic")
        self.toggle.set_sensitive(True)
        self.stop.set_sensitive(pending > 0 or bool(self._tokens))

        self.wpm.set(wpm)
        self.volume.set(round(volume * 100))
        voice = state.get("voice")
        if voice in self._voice_ids and time.monotonic() >= self._voice_hold_until:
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
        if not self._paused:
            elapsed += (time.monotonic() - self._stamp) * 1000.0
        elapsed += DISPLAY_DELAY_MS
        if elapsed >= self._duration > 0:
            self._render_word(None)
            self.progress.set_fraction(1.0)
            return True
        self._render_word(current_word(tokens, elapsed))
        if self._duration > 0:
            self.progress.set_fraction(min(1.0, elapsed / self._duration))
        return True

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


CSS = """
.pivot { color: #c0392b; }
"""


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
    Gtk, _ = _import_gtk()
    app = Gtk.Application(application_id="com.tompamon.rsvp.control")
    _install_css()
    app.connect("activate", lambda a: ControlWindow(a).present())
    return app.run(None) or 0


if __name__ == "__main__":
    raise SystemExit(main())
