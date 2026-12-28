"""GTK4 control window for the rsvp bridge: pause, wpm, voice, volume."""
import json
import subprocess
import threading
import urllib.error
import urllib.request

DEFAULT_BRIDGE = "http://127.0.0.1:8766"
WPM_MIN, WPM_MAX = 120, 900
POLL_MS = 300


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


def _import_gtk():
    import gi

    gi.require_version("Gtk", "4.0")
    from gi.repository import Gtk, GLib
    return Gtk, GLib


class Slider:
    """Label, scale and value readout wired to a callback."""

    def __init__(self, Gtk, name: str, lo: int, hi: int, step: int, on_change, suffix: str = ""):
        self._on_change = on_change
        self._syncing = False
        self.box = Gtk.Box(spacing=8)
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

    def _changed(self, scale):
        if self._syncing:
            return
        value = int(round(scale.get_value()))
        self.value_label.set_text(f"{value}{self.suffix}")
        self._on_change(value)

    def set(self, value: int):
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
        self._timer = 0

        self.window = Gtk.ApplicationWindow(application=app, title="RSVP Reader")
        self.window.set_default_size(440, 0)
        self.window.connect("close-request", self._on_close)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12,
                      margin_top=16, margin_bottom=16, margin_start=16, margin_end=16)
        self.window.set_child(box)

        self.status = Gtk.Label(label="not connected", xalign=0)
        self.status.add_css_class("dim-label")
        box.append(self.status)

        self.word = Gtk.Label(label="—")
        self.word.add_css_class("title-1")
        self.word.set_ellipsize(3)
        box.append(self.word)

        self.progress = Gtk.ProgressBar()
        box.append(self.progress)

        buttons = Gtk.Box(spacing=8)
        self.toggle = Gtk.Button(label="Pause")
        self.toggle.connect("clicked", lambda *_: self._toggle())
        self.stop = Gtk.Button(label="Stop")
        self.stop.connect("clicked", lambda *_: self._queue(self._post, "/stop"))
        self.restart = Gtk.Button(label="Restart bridge")
        self.restart.connect("clicked", lambda *_: self._queue(self._systemctl, "restart"))
        for button in (self.toggle, self.stop, self.restart):
            buttons.append(button)
        box.append(buttons)

        self.wpm = Slider(Gtk, "WPM", WPM_MIN, WPM_MAX, 10, self._set_wpm)
        box.append(self.wpm.box)
        self.volume = Slider(Gtk, "Volume", 0, 100, 5, self._set_volume, suffix="%")
        box.append(self.volume.box)

        voice_row = Gtk.Box(spacing=8)
        voice_row.append(Gtk.Label(label="Voice"))
        self.voice = Gtk.DropDown.new_from_strings(["—"])
        self.voice.set_hexpand(True)
        self.voice.connect("notify::selected", self._on_voice)
        voice_row.append(self.voice)
        box.append(voice_row)

    def _set_wpm(self, wpm: int):
        self._queue(self._send_config, {"wpm": wpm})

    def _set_volume(self, pct: int):
        self._queue(self._send_config, {"volume": round(pct / 100.0, 2)})

    def _toggle(self):
        self._queue(self._post, "/resume" if self._paused else "/pause")

    def _on_voice(self, dropdown, _param):
        idx = dropdown.get_selected()
        if 0 <= idx < len(self._voice_ids):
            self._queue(self._send_config, {"voice": self._voice_ids[idx]})

    def _queue(self, fn, *args):
        threading.Thread(target=fn, args=args, daemon=True).start()

    def _post(self, path: str):
        self.client.post(path)
        self._GLib.idle_add(self._poll)

    def _send_config(self, payload: dict):
        self.client.post("/config", payload)
        self._GLib.idle_add(self._poll)

    def _systemctl(self, action: str):
        systemctl(action)
        self._GLib.idle_add(self._poll)

    def _load_voices(self):
        info = self.client.voices()
        if not info:
            return
        self._voices_loaded = True
        self._voice_ids = [v["id"] for v in info.get("voices", [])]
        labels = [v["label"] for v in info.get("voices", [])]
        self.voice.set_model(self._Gtk.StringList.new(labels or ["—"]))
        current = info.get("current")
        if current in self._voice_ids:
            self.voice.set_selected(self._voice_ids.index(current))

    def _poll(self) -> bool:
        state = self.client.state()
        if state is None:
            if self._reachable:
                self._reachable = False
                self._apply_offline()
            return False
        if not self._reachable or not self._voices_loaded:
            self._reachable = True
            self._load_voices()
        self._apply_state(state)
        return False

    def _apply_offline(self):
        self.status.set_text("bridge not running")
        self.word.set_text("—")
        self.progress.set_fraction(0.0)
        self.toggle.set_sensitive(False)
        self.stop.set_sensitive(False)

    def _apply_state(self, state: dict):
        self._paused = bool(state.get("paused"))
        pending = int(state.get("pending") or 0)
        wpm = int(state.get("wpm") or 300)
        volume = float(state.get("volume") if state.get("volume") is not None else 1.0)
        word = state.get("word")
        duration = float(state.get("duration_ms") or 0.0)
        elapsed = float(state.get("elapsed_ms") or 0.0)

        if self._paused:
            self.status.set_text(f"paused · {wpm} wpm · {pending} queued")
        elif word:
            self.status.set_text(f"speaking · {wpm} wpm · {pending} queued")
        else:
            self.status.set_text(f"idle · {wpm} wpm · {pending} queued")
        self.word.set_text(word or "—")
        self.progress.set_fraction(min(1.0, elapsed / duration) if duration > 0 else 0.0)
        self.toggle.set_label("Play" if self._paused else "Pause")
        self.toggle.set_sensitive(True)
        self.stop.set_sensitive(pending > 0 or word is not None)

        self.wpm.set(wpm)
        self.volume.set(round(volume * 100))
        voice = state.get("voice")
        if voice in self._voice_ids:
            self.voice.set_selected(self._voice_ids.index(voice))

    def _on_close(self, *_args):
        if self._timer:
            self._GLib.source_remove(self._timer)
            self._timer = 0
        return False

    def present(self):
        self.window.present()
        self._poll()
        self._timer = self._GLib.timeout_add(POLL_MS, self._poll)


def main(_argv=None) -> int:
    Gtk, _ = _import_gtk()
    app = Gtk.Application(application_id="com.tompamon.rsvp.control")
    app.connect("activate", lambda a: ControlWindow(a).present())
    return app.run(None) or 0


if __name__ == "__main__":
    raise SystemExit(main())
