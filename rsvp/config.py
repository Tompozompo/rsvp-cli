"""Persisted bridge settings (wpm, voice, volume) in ~/.local/share/rsvp/config.json."""
import json
from pathlib import Path

CONFIG_PATH = Path.home() / ".local" / "share" / "rsvp" / "config.json"


class Settings:
    """Reads/writes the bridge config file; unknown keys are ignored on load."""

    def __init__(self, path: Path = CONFIG_PATH):
        self.path = path

    KEYS = ("wpm", "voice", "volume", "pause_ms")

    def update(self, values: dict) -> dict:
        """Merge known keys into the saved config and persist."""
        data = self.load()
        data.update({k: v for k, v in values.items() if k in self.KEYS and v is not None})
        self.save(data)
        return data

    def load(self) -> dict:
        try:
            data = json.loads(self.path.read_text())
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def save(self, values: dict) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(values, indent=2))
