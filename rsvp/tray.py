"""StatusNotifierItem tray icon for the rsvp bridge (GNOME AppIndicator host)."""
import json
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

import dbus
import dbus.mainloop.glib
import dbus.service
from gi.repository import GLib

BRIDGE = "http://127.0.0.1:8766"
POLL_MS = 1000
POLL_SECONDS = POLL_MS / 1000.0

SNI_PATH = "/StatusNotifierItem"
MENU_PATH = "/MenuBar"
BUS_NAME = "org.kde.StatusNotifierItem-rsvp"
WATCHER = ("org.kde.StatusNotifierWatcher", "/StatusNotifierWatcher")

ICON_IDLE = "audio-volume-muted-symbolic"
ICON_PLAYING = "audio-volume-high-symbolic"
ICON_PAUSED = "media-playback-pause-symbolic"

ITEM_ID_STATUS = 1
ITEM_ID_TOGGLE = 2
ITEM_ID_STOP = 3
ITEM_ID_WINDOW = 4
ITEM_ID_RESTART = 5
ITEM_ID_QUIT = 6

REPO_DIR = Path(__file__).resolve().parent.parent


def _request(method: str, path: str, timeout: float = 1.5) -> dict | None:
    req = urllib.request.Request(BRIDGE + path, method=method,
                                 data=b"" if method == "POST" else None)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read())
    except (urllib.error.URLError, TimeoutError, ValueError):
        return None


class BridgeState:
    """Polls GET /state and derives the tray presentation."""

    def __init__(self):
        self.reachable = False
        self.paused = False
        self.pending = 0
        self.wpm = 300

    def poll(self) -> None:
        data = _request("GET", "/state")
        reachable = bool(data and data.get("ok"))
        paused = bool(data.get("paused")) if reachable else False
        pending = int(data.get("pending") or 0) if reachable else 0
        wpm = int(data.get("wpm") or 300) if reachable else 300
        self.reachable, self.paused, self.pending, self.wpm = reachable, paused, pending, wpm

    @property
    def icon(self) -> str:
        if self.paused:
            return ICON_PAUSED
        return ICON_PLAYING if self.pending > 0 else ICON_IDLE

    @property
    def status_text(self) -> str:
        if not self.reachable:
            return "not running"
        state = "paused" if self.paused else ("speaking" if self.pending else "idle")
        return f"{state} · {self.wpm} wpm"

    @property
    def toggle_label(self) -> str:
        if not self.reachable:
            return "Start bridge"
        return "Play" if self.paused else "Pause"


class TrayMenu(dbus.service.Object):
    """com.canonical.dbusmenu exposing the indicator's popup menu."""

    def __init__(self, bus, path, tray):
        super().__init__(bus, path)
        self._tray = tray

    def _properties(self, item_id: int) -> dict:
        s = self._tray.state
        if item_id == 0:
            return {"children-display": dbus.String("submenu")}
        if item_id == ITEM_ID_STATUS:
            return {"label": dbus.String(s.status_text),
                    "enabled": dbus.Boolean(False),
                    "visible": dbus.Boolean(True)}
        labels = {
            ITEM_ID_TOGGLE: s.toggle_label,
            ITEM_ID_STOP: "Stop",
            ITEM_ID_WINDOW: "Controls…",
            ITEM_ID_RESTART: "Restart bridge",
            ITEM_ID_QUIT: "Quit bridge",
        }
        if item_id not in labels:
            return {}
        enabled = True if item_id == ITEM_ID_TOGGLE and not s.reachable else s.reachable
        return {"label": dbus.String(labels[item_id]),
                "enabled": dbus.Boolean(enabled),
                "visible": dbus.Boolean(True)}

    def _layout(self, item_id: int):
        children = [dbus.Struct((dbus.Int32(child),
                                 dbus.Dictionary(self._properties(child), signature="sv"),
                                 dbus.Array([], signature="v")),
                                signature="ia{sv}av")
                    for child in self._children(item_id)]
        return dbus.Struct((dbus.Int32(item_id),
                            dbus.Dictionary(self._properties(item_id), signature="sv"),
                            dbus.Array(children, signature="v")),
                           signature="ia{sv}av")

    @staticmethod
    def _children(item_id: int) -> list[int]:
        if item_id != 0:
            return []
        return [ITEM_ID_STATUS, ITEM_ID_TOGGLE, ITEM_ID_STOP, ITEM_ID_WINDOW,
                ITEM_ID_RESTART, ITEM_ID_QUIT]

    @dbus.service.method("com.canonical.dbusmenu", in_signature="iias", out_signature="u(ia{sv}av)",
                         sender_keyword="sender")
    def GetLayout(self, parent_id, recursion_depth, property_names, sender=None):
        return (dbus.UInt32(self._tray.revision), self._layout(int(parent_id)))

    @dbus.service.method("com.canonical.dbusmenu", in_signature="i", out_signature="b",
                         sender_keyword="sender")
    def AboutToShow(self, item_id, sender=None):
        return False

    @dbus.service.method("com.canonical.dbusmenu", in_signature="aias", out_signature="a(ia{sv})",
                         sender_keyword="sender")
    def GetGroupProperties(self, item_ids, property_names, sender=None):
        ids = [int(i) for i in item_ids] or self._all_ids()
        return dbus.Array([(dbus.Int32(i), dbus.Dictionary(self._properties(i), signature="sv"))
                           for i in ids], signature="(ia{sv})")

    @dbus.service.method("com.canonical.dbusmenu", in_signature="ias", out_signature="v",
                         sender_keyword="sender")
    def GetProperty(self, item_id, name, sender=None):
        return self._properties(int(item_id)).get(str(name), dbus.String(""))

    @dbus.service.method("com.canonical.dbusmenu", in_signature="isvu", out_signature="",
                         sender_keyword="sender")
    def Event(self, item_id, event_id, data, timestamp, sender=None):
        if str(event_id) == "clicked":
            self._tray.activate(int(item_id))

    @dbus.service.method("com.canonical.dbusmenu", in_signature="ai", out_signature="ai",
                         sender_keyword="sender")
    def EventGroup(self, events, sender=None):
        return dbus.Array([], signature="i")

    @dbus.service.signal("com.canonical.dbusmenu", signature="ii")
    def ItemsPropertiesUpdated(self, updated, removed):
        pass

    @dbus.service.signal("com.canonical.dbusmenu", signature="u")
    def LayoutUpdated(self, revision):
        pass

    def _all_ids(self) -> list[int]:
        return [0] + self._children(0)

    def refresh(self) -> None:
        self.LayoutUpdated(dbus.UInt32(self._tray.revision))


class TrayItem(dbus.service.Object):
    """org.kde.StatusNotifierItem (AppIndicator/SNI)."""

    def __init__(self, bus, path, tray):
        super().__init__(bus, path)
        self._tray = tray

    def _props(self) -> dict:
        return {
            "Category": dbus.String("ApplicationStatus", variant_level=1),
            "Id": dbus.String("rsvp", variant_level=1),
            "Title": dbus.String("RSVP Reader", variant_level=1),
            "Status": dbus.String("Active", variant_level=1),
            "IconName": dbus.String(self._tray.state.icon, variant_level=1),
            "IconThemePath": dbus.String("", variant_level=1),
            "ItemIsMenu": dbus.Boolean(False, variant_level=1),
            "Menu": dbus.ObjectPath(MENU_PATH, variant_level=1),
            "ToolTip": dbus.Struct((dbus.String(""), dbus.Array([], signature="(iiay)"),
                                    dbus.String("RSVP Reader"), dbus.String(self._tray.state.status_text)),
                                   signature="sa(iiay)ss", variant_level=1),
        }

    @dbus.service.method(dbus.PROPERTIES_IFACE, in_signature="ss", out_signature="v")
    def Get(self, interface, name):
        return self._props().get(str(name), dbus.String("", variant_level=1))

    @dbus.service.method(dbus.PROPERTIES_IFACE, in_signature="s", out_signature="a{sv}")
    def GetAll(self, interface):
        return dbus.Dictionary(self._props(), signature="sv")

    @dbus.service.method("org.kde.StatusNotifierItem", in_signature="ii", out_signature="")
    def Activate(self, x, y):
        self._tray.activate(ITEM_ID_TOGGLE)

    @dbus.service.method("org.kde.StatusNotifierItem", in_signature="ii", out_signature="")
    def SecondaryActivate(self, x, y):
        pass

    @dbus.service.method("org.kde.StatusNotifierItem", in_signature="ii", out_signature="")
    def ContextMenu(self, x, y):
        pass

    @dbus.service.signal("org.kde.StatusNotifierItem", signature="")
    def NewIcon(self):
        pass

    @dbus.service.signal("org.kde.StatusNotifierItem", signature="")
    def NewToolTip(self):
        pass

    @dbus.service.signal("org.kde.StatusNotifierItem", signature="s")
    def NewStatus(self, status):
        pass

    def refresh(self) -> None:
        self.NewIcon()
        self.NewToolTip()


class Tray:
    """Wires the SNI item + dbusmenu to the bridge state poller."""

    def __init__(self, bus, state: BridgeState | None = None):
        self.bus = bus
        self.state = state or BridgeState()
        self.revision = 1
        self._busy = False
        self.menu = TrayMenu(bus, MENU_PATH, self)
        self.item = TrayItem(bus, SNI_PATH, self)

    def register(self) -> None:
        watcher = self.bus.get_object(*WATCHER)
        watcher.RegisterStatusNotifierItem(BUS_NAME, dbus_interface=WATCHER[0])

    def poll(self) -> bool:
        before = (self.state.reachable, self.state.paused, self.state.pending, self.state.wpm)
        self.state.poll()
        after = (self.state.reachable, self.state.paused, self.state.pending, self.state.wpm)
        if after != before:
            self.revision += 1
            self.menu.refresh()
            self.item.refresh()
        return True

    def activate(self, item_id: int) -> None:
        if item_id == ITEM_ID_TOGGLE:
            if not self.state.reachable:
                self._systemctl("start")
            else:
                self._post("/resume" if self.state.paused else "/pause")
        elif item_id == ITEM_ID_STOP:
            self._post("/stop")
        elif item_id == ITEM_ID_WINDOW:
            self._open_window()
        elif item_id == ITEM_ID_RESTART:
            self._systemctl("restart")
        elif item_id == ITEM_ID_QUIT:
            self._systemctl("stop")

    def _post(self, path: str) -> None:
        threading.Thread(target=lambda: (_request("POST", path), self.poll()), daemon=True).start()

    @staticmethod
    def _open_window() -> None:
        subprocess.Popen([sys.executable, "-m", "rsvp.window"], cwd=str(REPO_DIR))

    def _systemctl(self, action: str) -> None:
        if self._busy:
            return
        self._busy = True

        def run():
            try:
                subprocess.run(["systemctl", "--user", action, "rsvp-serve"],
                               check=False, timeout=10)
            finally:
                self._busy = False
            GLib.timeout_add(500, self._poll_once)

        threading.Thread(target=run, daemon=True).start()

    def _poll_once(self) -> bool:
        self.poll()
        return False


def main(_argv=None) -> int:
    dbus.mainloop.glib.DBusGMainLoop(set_as_default=True)
    bus = dbus.SessionBus()
    bus_name = dbus.service.BusName(BUS_NAME, bus)
    tray = Tray(bus)
    tray.register()
    tray.poll()
    GLib.timeout_add(POLL_MS, tray.poll)
    loop = GLib.MainLoop()
    try:
        loop.run()
    except KeyboardInterrupt:
        pass
    del bus_name
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
