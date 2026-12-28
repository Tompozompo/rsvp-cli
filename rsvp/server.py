"""HTTP bridge: POST text to /say, control playback, MCP at /mcp."""
import json
import queue
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .config import Settings
from .mcp import McpHandler, handle_jsonrpc
from .speaker import Speaker
from .voice import available_voices

WPM_RANGE = (60, 1200)
DEFAULT_ORIGINS = {"https://tompamon.com", "http://localhost:8765", "http://127.0.0.1:8765"}


class EventHub:
    """Fan-out of player events to SSE subscribers."""

    def __init__(self):
        self._subscribers: list[queue.Queue] = []
        self._lock = threading.Lock()
        self._last: dict | None = None

    def publish(self, event: dict) -> None:
        with self._lock:
            self._last = event
            for q in self._subscribers:
                q.put(event)

    @property
    def last(self) -> dict | None:
        with self._lock:
            return self._last

    def subscribe(self) -> queue.Queue:
        q: queue.Queue = queue.Queue()
        with self._lock:
            self._subscribers.append(q)
            if self._last is not None:
                q.put(self._last)
        return q

    def unsubscribe(self, q: queue.Queue) -> None:
        with self._lock:
            if q in self._subscribers:
                self._subscribers.remove(q)


class Bridge:
    """Routes bridge commands; shared by the HTTP handler's POST endpoints."""

    def __init__(self, speaker: Speaker, settings: Settings, hub: EventHub):
        self.speaker = speaker
        self.settings = settings
        self.hub = hub
        self.mcp = McpHandler(speaker)

    def say(self, text: str) -> dict:
        if not text.strip():
            raise BadRequest("empty text")
        self.speaker.say(text)
        return {"ok": True, "pending": self.speaker.pending()}

    def configure(self, payload: dict) -> dict:
        if "wpm" in payload:
            wpm = payload["wpm"]
            if not isinstance(wpm, int) or not WPM_RANGE[0] <= wpm <= WPM_RANGE[1]:
                raise BadRequest(f"wpm must be an int in {WPM_RANGE[0]}..{WPM_RANGE[1]}")
            self.speaker.wpm = wpm
        if "voice" in payload:
            voice = payload["voice"]
            if not isinstance(voice, str) or voice not in {v["id"] for v in available_voices()}:
                raise BadRequest("unknown voice")
            self.speaker.set_voice(voice)
        if "volume" in payload:
            self._apply_volume(payload["volume"])
        if "pause_ms" in payload:
            pause_ms = payload["pause_ms"]
            if not isinstance(pause_ms, (int, float)) or not 0 <= pause_ms <= 2000:
                raise BadRequest("pause_ms must be a number in 0..2000")
            self.speaker.pause_ms = float(pause_ms)
        self.settings.update({"wpm": self.speaker.wpm, "voice": self.speaker.voice,
                              "volume": self.speaker.volume, "pause_ms": self.speaker.pause_ms})
        return {"ok": True, "wpm": self.speaker.wpm, "voice": self.speaker.voice,
                "volume": self.speaker.volume, "pause_ms": self.speaker.pause_ms}

    def set_volume(self, volume) -> dict:
        self._apply_volume(volume)
        return {"ok": True, "volume": self.speaker.volume}

    def _apply_volume(self, volume):
        if not isinstance(volume, (int, float)) or not 0.0 <= volume <= 1.0:
            raise BadRequest("volume must be a number in 0..1")
        self.speaker.set_volume(float(volume))
        self.settings.update({"volume": self.speaker.volume})

    def seek(self, payload: dict) -> dict:
        index, direction = payload.get("index"), payload.get("direction")
        if index is None and direction not in ("next", "prev"):
            raise BadRequest("seek needs index or direction next|prev")
        return {"ok": True, "seeking": self.speaker.seek(index=index, direction=direction)}

    def pause(self) -> dict:
        self.speaker.pause()
        return {"ok": True, "paused": True}

    def resume(self) -> dict:
        self.speaker.resume()
        return {"ok": True, "paused": False}

    def stop(self) -> dict:
        self.speaker.clear()
        return {"ok": True, "pending": self.speaker.pending()}

    def state(self) -> dict:
        return {"ok": True, **self.speaker.snapshot()}

    def voices(self) -> dict:
        return {"ok": True, "voices": available_voices(), "current": self.speaker.voice}

    def mcp_rpc(self, payload) -> list[dict] | None:
        return handle_jsonrpc(self.mcp, payload)


class BadRequest(Exception):
    """Raised by Bridge routes; the handler turns it into a 400."""


def make_handler(speaker: Speaker, hub: EventHub | None = None,
                 allowed_origins: set[str] | None = None,
                 settings: Settings | None = None):
    hub = hub or EventHub()
    settings = settings if settings is not None else Settings()
    bridge = Bridge(speaker, settings, hub)
    allowed_origins = allowed_origins or DEFAULT_ORIGINS

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def do_OPTIONS(self):
            self.send_response(204)
            self._headers()
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_GET(self):
            path = self.path.split("?")[0]
            if path == "/events":
                self._events()
            elif path in ("/", "/state"):
                self._json(bridge.state())
            elif path == "/voices":
                self._json(bridge.voices())
            elif path == "/mcp":
                self.send_error(405, "use POST for /mcp")
            else:
                self.send_error(404)

        def do_POST(self):
            path = self.path.split("?")[0]
            body = self._body()
            if path == "/mcp":
                self._mcp(body)
                return
            if path == "/say":
                self._guard(lambda: bridge.say(body.decode("utf-8", "replace")))
                return
            handlers = {
                "/pause": bridge.pause,
                "/resume": bridge.resume,
                "/stop": bridge.stop,
                "/config": lambda: bridge.configure(self._json_body(body)),
                "/volume": lambda: bridge.set_volume(self._json_body(body).get("volume")),
                "/seek": lambda: bridge.seek(self._json_body(body)),
            }
            if path not in handlers:
                self.send_error(404)
                return
            self._guard(handlers[path])

        def _guard(self, fn):
            try:
                self._json(fn())
            except BadRequest as err:
                self.send_error(400, str(err))

        def _events(self):
            self.send_response(200)
            self._headers()
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "keep-alive")
            self.end_headers()
            q = hub.subscribe()
            try:
                self.wfile.write(b": connected\n\n")
                self.wfile.flush()
                while True:
                    try:
                        event = q.get(timeout=15)
                    except queue.Empty:
                        self.wfile.write(b": ping\n\n")
                        self.wfile.flush()
                        continue
                    payload = json.dumps(event).encode()
                    self.wfile.write(b"event: utterance\ndata: " + payload + b"\n\n")
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                pass
            finally:
                hub.unsubscribe(q)

        def _body(self) -> bytes:
            length = int(self.headers.get("Content-Length") or 0)
            return self.rfile.read(length) if length else b""

        def _json_body(self, body: bytes) -> dict:
            try:
                payload = json.loads(body.decode("utf-8")) if body else {}
            except (UnicodeDecodeError, json.JSONDecodeError):
                raise BadRequest("invalid json")
            if not isinstance(payload, dict):
                raise BadRequest("json object expected")
            return payload

        def _mcp(self, body: bytes):
            try:
                payload = json.loads(body.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                self.send_error(400, "invalid json")
                return
            responses = bridge.mcp_rpc(payload)
            if responses is None:
                self.send_response(202)
                self._headers()
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            self._json(responses[0] if len(responses) == 1 else responses)

        def _headers(self):
            origin = self.headers.get("Origin")
            allowed = origin if origin and (origin in allowed_origins or "*" in allowed_origins) else None
            self.send_header("Access-Control-Allow-Origin", allowed or "*")
            if allowed:
                self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")

        def _json(self, payload: dict):
            body = json.dumps(payload).encode()
            self.send_response(200)
            self._headers()
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, fmt, *args):
            print(f"{self.command} {self.path} -> {fmt % args}", file=sys.stderr, flush=True)

    return Handler


def serve(speaker: Speaker, host: str = "127.0.0.1", port: int = 8766,
          hub: EventHub | None = None, allowed_origins: set[str] | None = None) -> None:
    server = ThreadingHTTPServer((host, port), make_handler(speaker, hub, allowed_origins))
    server.serve_forever()
