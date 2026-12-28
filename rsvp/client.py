"""HTTP client + systemd helper shared by the tray and the control window."""
import json
import subprocess
import urllib.error
import urllib.request

DEFAULT_BRIDGE = "http://127.0.0.1:8766"


class BridgeClient:
    """Thin HTTP client for the local rsvp bridge; returns None when unreachable."""

    def __init__(self, base: str = DEFAULT_BRIDGE, timeout: float = 1.0):
        self.base = base.rstrip("/")
        self.timeout = timeout

    def get(self, path: str) -> dict | None:
        return self.fetch(urllib.request.Request(self.base + path), self.timeout)

    def post(self, path: str, payload: dict | None = None) -> dict | None:
        data = json.dumps(payload).encode() if payload is not None else b""
        req = urllib.request.Request(self.base + path, data=data, method="POST",
                                     headers={"Content-Type": "application/json"})
        return self.fetch(req, self.timeout)

    @staticmethod
    def fetch(req: urllib.request.Request, timeout: float) -> dict | None:
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read())
        except (urllib.error.URLError, TimeoutError, ValueError):
            return None

    def state(self) -> dict | None:
        return self.get("/state")

    def voices(self) -> dict | None:
        return self.get("/voices")


def systemctl(action: str) -> None:
    subprocess.run(["systemctl", "--user", action, "rsvp-serve"], check=False, timeout=10)
