"""Render the hosted page's demo clip + word timeline from the same espeak path."""
import json
import subprocess
import tempfile
import wave
from pathlib import Path

import sys
from pathlib import Path as _P
sys.path.insert(0, str(_P(__file__).resolve().parent.parent))

from rsvp.speech import Speech

DEMO_TEXT = (
    "This is the RSVP reader. One word at a time, aligned to the voice you hear. "
    "The audio clock drives the display. No timer, no drift: what you see is what is being spoken."
)
WPM = 250


def main():
    out_dir = Path(__file__).parent
    utt = Speech().prepare(DEMO_TEXT, wpm=WPM)
    with tempfile.TemporaryDirectory() as tmp:
        wav = Path(tmp) / "demo.wav"
        with wave.open(str(wav), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(utt.sample_rate)
            w.writeframes(utt.pcm.tobytes())
        mp3 = out_dir / "rsvp-demo.mp3"
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(wav),
                        "-codec:a", "libmp3lame", "-b:a", "64k", str(mp3)], check=True)

    timeline = {
        "text": DEMO_TEXT,
        "wpm": WPM,
        "duration_ms": round(utt.duration_ms, 1),
        "tokens": [[t.text, round(ms, 1)] for t, ms in zip(utt.tokens, utt.times_ms)],
    }
    (out_dir / "demo.json").write_text(json.dumps(timeline, ensure_ascii=False))
    print(f"{mp3.stat().st_size} bytes, {len(utt.tokens)} tokens, {utt.duration_ms:.0f} ms")


if __name__ == "__main__":
    main()
