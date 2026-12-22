import argparse
import signal
import sys
import threading

from .player import Player
from .server import EventHub, serve
from .speaker import Speaker
from .speech import Speech
from .view import TerminalView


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
    return p.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)

    if args.serve:
        hub = EventHub()
        speaker = Speaker(wpm=args.wpm, on_event=hub.publish)
        threading.Thread(target=serve, args=(speaker, "127.0.0.1", args.port, hub),
                         daemon=True).start()
        if args.watch_lumo:
            from .watcher import LumoWatcher
            watcher = LumoWatcher(speaker.say)
            threading.Thread(target=watcher.run, daemon=True).start()
        print(f"rsvp listening on http://127.0.0.1:{args.port}/say", file=sys.stderr)
        try:
            speaker.run(forever=True)
        except KeyboardInterrupt:
            speaker.stop()
        return 0

    text = " ".join(args.text) if args.text else sys.stdin.read()
    if not text.strip():
        print("no text", file=sys.stderr)
        return 2

    utt = Speech().prepare(text, wpm=args.wpm)
    view = TerminalView()
    view.begin(utt)

    stop = threading.Event()
    signal.signal(signal.SIGINT, lambda *_: stop.set())

    if args.no_sound:
        view.frame(utt.duration_ms)
        view.end()
        return 0

    Player().play(utt.pcm, utt.sample_rate, view.frame, stop)
    view.end()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
