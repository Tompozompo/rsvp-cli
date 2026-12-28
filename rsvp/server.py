import json
import queue
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .mcp import McpHandler, handle_jsonrpc
from .speaker import Speaker
from .config import Settings
from .voice import available_voices, make_voice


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


def _cors_origins(origin: str | None, allowed: set[str]) -> str | None:
    if origin and (origin in allowed or "*" in allowed):
        return origin
    return None


def make_handler(speaker: Speaker, hub: EventHub | None = None,
                 allowed_origins: set[str] | None = None,
                 settings: Settings | None = None):
    hub = hub or EventHub()
    settings = settings if settings is not None else Settings()
    mcp = McpHandler(speaker)
    allowed_origins = allowed_origins or {"https://tompamon.com", "http://localhost:8765",
                                          "http://127.0.0.1:8765"}

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def _cors(self):
            origin = _cors_origins(self.headers.get("Origin"), allowed_origins)
            if origin:
                self.send_header("Access-Control-Allow-Origin", origin)
                self.send_header("Vary", "Origin")
            else:
                self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")

        def do_OPTIONS(self):
            self.send_response(204)
            self._cors()
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_GET(self):
            path = self.path.split("?")[0]
            if path == "/events":
                self._events()
            elif path in ("/", "/state"):
                self._json({"ok": True, **speaker.snapshot()})
            elif path == "/voices":
                self._json({"ok": True, "voices": available_voices(), "current": speaker.voice})
            elif path == "/mcp":
                self.send_error(405, "use POST for /mcp")
            else:
                self.send_error(404)

        def _events(self):
            self.send_response(200)
            self._cors()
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

        def do_POST(self):
            path = self.path.split("?")[0]
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length) if length else b""
            if path == "/mcp":
                self._mcp(body)
                return
            if path == "/config":
                payload = self._json_body(body)
                if payload is None:
                    return
                self._configure(payload)
                return
            if path == "/pause":
                speaker.pause()
                self._json({"ok": True, "paused": True})
                return
            if path == "/resume":
                speaker.resume()
                self._json({"ok": True, "paused": False})
                return
            if path == "/stop":
                speaker.clear()
                self._json({"ok": True, "pending": speaker.pending()})
                return
            if path == "/volume":
                payload = self._json_body(body)
                if payload is None:
                    return
                self._configure_volume(payload.get("volume"))
                return
            if path == "/seek":
                payload = self._json_body(body)
                if payload is None:
                    return
                self._seek(payload)
                return
            if path != "/say":
                self.send_error(404)
                return
            text = body.decode("utf-8", "replace")
            if not text.strip():
                self.send_error(400, "empty text")
                return
            speaker.say(text)
            self._json({"ok": True, "pending": speaker.pending()})

        def _configure(self, payload: dict):
            wpm = payload.get("wpm")
            if wpm is not None:
                if not isinstance(wpm, int) or not 60 <= wpm <= 1200:
                    self.send_error(400, "wpm must be an int in 60..1200")
                    return
                speaker.wpm = wpm
            voice_id = payload.get("voice")
            if voice_id is not None:
                if not isinstance(voice_id, str) or voice_id not in {v["id"] for v in available_voices()}:
                    self.send_error(400, "unknown voice")
                    return
                speaker.set_voice(voice_id)
            volume = payload.get("volume")
            if volume is not None:
                if not isinstance(volume, (int, float)) or not 0.0 <= volume <= 1.0:
                    self.send_error(400, "volume must be a number in 0..1")
                    return
                speaker.set_volume(float(volume))
            settings.update({"wpm": speaker.wpm, "voice": speaker.voice,
                             "volume": speaker.volume})
            self._json({"ok": True, "wpm": speaker.wpm, "voice": speaker.voice,
                        "volume": speaker.volume})

        def _configure_volume(self, volume):
            if not isinstance(volume, (int, float)) or not 0.0 <= volume <= 1.0:
                self.send_error(400, "volume must be a number in 0..1")
                return
            speaker.set_volume(float(volume))
            settings.update({"volume": speaker.volume})
            self._json({"ok": True, "volume": speaker.volume})

        def _seek(self, payload: dict):
            index = payload.get("index")
            direction = payload.get("direction")
            if index is None and direction not in ("next", "prev"):
                self.send_error(400, "seek needs index or direction next|prev")
                return
            found = speaker.seek(index=index, direction=direction)
            self._json({"ok": True, "seeking": found})

        def _json_body(self, body: bytes):
            try:
                payload = json.loads(body.decode("utf-8")) if body else {}
            except (UnicodeDecodeError, json.JSONDecodeError):
                self.send_error(400, "invalid json")
                return None
            if not isinstance(payload, dict):
                self.send_error(400, "json object expected")
                return None
            return payload

        def _mcp(self, body: bytes):
            try:
                payload = json.loads(body.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                self.send_error(400, "invalid json")
                return
            responses = handle_jsonrpc(mcp, payload)
            if responses is None:
                self.send_response(202)
                self._cors()
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            data = json.dumps(responses[0] if len(responses) == 1 else responses).encode()
            self.send_response(200)
            self._cors()
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _json(self, payload: dict):
            body = json.dumps(payload).encode()
            self.send_response(200)
            self._cors()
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
