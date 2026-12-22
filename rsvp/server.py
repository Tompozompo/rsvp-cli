import json
import queue
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .speaker import Speaker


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
                 allowed_origins: set[str] | None = None):
    hub = hub or EventHub()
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
                self._json({"ok": True, "pending": speaker.pending(), "wpm": speaker.wpm})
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
            if self.path.split("?")[0] != "/say":
                self.send_error(404)
                return
            length = int(self.headers.get("Content-Length") or 0)
            text = self.rfile.read(length).decode("utf-8", "replace")
            if not text.strip():
                self.send_error(400, "empty text")
                return
            speaker.say(text)
            self._json({"ok": True, "pending": speaker.pending()})

        def _json(self, payload: dict):
            body = json.dumps(payload).encode()
            self.send_response(200)
            self._cors()
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    return Handler


def serve(speaker: Speaker, host: str = "127.0.0.1", port: int = 8766,
          hub: EventHub | None = None, allowed_origins: set[str] | None = None) -> None:
    server = ThreadingHTTPServer((host, port), make_handler(speaker, hub, allowed_origins))
    server.serve_forever()
