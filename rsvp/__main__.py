import argparse
import signal
import sys
import threading

from .config import Settings
from .player import Player
from .server import EventHub, serve
from .speaker import Speaker
from .speech import Speech
from .view import TerminalView
from .voice import available_voices, make_voice


def parse_args(argv=None):
    p = argparse.ArgumentParser(prog="rsvp", description="RSVP speed reader with synced speech.")
    p.add_argument("text", nargs="*", help="text to read (or stdin if omitted)")
    p.add_argument("-w", "--wpm", type=int, default=300, help="speaking rate (default 300)")
    p.add_argument("--no-sound", action="store_true", help="print only, no audio")
    p.add_argument("--serve", action="store_true",
                   help="listen on 127.0.0.1:8766 and read text POSTed to /say")
    p.add_argument("--port", type=int, default=8766, help="port for --serve (default 8766)")
    p.add_argument("--watch-lumo", action="store_true",
                   help="with --serve: speak each finished Lumo desktop reply")
    p.add_argument("--voice", default=None, help="voice id (see --list-voices)")
    p.add_argument("--list-voices", action="store_true", help="list available voices and exit")
    return p.parse_args(argv)


def _load_voice(voice_id: str | None) -> Speech:
    """Speech for a voice id; a missing/broken model falls back to espeak."""
    if not voice_id:
        return Speech()
    try:
        return Speech(voice=make_voice(voice_id))
    except (ValueError, OSError):
        return Speech()


def _serve(args) -> int:
    hub = EventHub()
    saved = Settings().load()
    speaker = Speaker(speech=_load_voice(args.voice or saved.get("voice")),
                      wpm=saved.get("wpm") or args.wpm, on_event=hub.publish)
    speaker.set_volume(saved.get("volume", 1.0))
    speaker.pause_ms = saved.get("pause_ms", 0.0)
    threading.Thread(target=serve, args=(speaker, "127.0.0.1", args.port, hub),
                     daemon=True).start()
    if args.watch_lumo:
        from .watcher import LumoWatcher
        threading.Thread(target=LumoWatcher(speaker.say).run, daemon=True).start()
    print(f"rsvp listening on http://127.0.0.1:{args.port}/say", file=sys.stderr)
    try:
        speaker.run(forever=True)
    except KeyboardInterrupt:
        speaker.stop()
    return 0


def _read_terminal(args) -> int:
    text = " ".join(args.text) if args.text else sys.stdin.read()
    if not text.strip():
        print("no text", file=sys.stderr)
        return 2
    utt = _load_voice(args.voice).prepare(text, wpm=args.wpm)
    view = TerminalView()
    view.begin(utt)
    if args.no_sound:
        view.frame(utt.duration_ms)
        view.end()
        return 0
    stop = threading.Event()
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    Player().play(utt.pcm, utt.sample_rate, view.frame, stop)
    view.end()
    return 0


def main(argv=None):
    args = parse_args(argv)
    if args.list_voices:
        for v in available_voices():
            print(f"{v['id']}\t{v['label']}")
        return 0
    return _serve(args) if args.serve else _read_terminal(args)


if __name__ == "__main__":
    raise SystemExit(main())
