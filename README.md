# rsvp — terminal RSVP reader with synced speech

Shows one word at a time (pivot-aligned) while an audio voice reads the same
sentence. The **audio clock is the master clock**: word timestamps come out of
the speech synthesizer together with the PCM, so the word on screen is the word
being spoken — no timer interpolation, no boundary-event guessing.

## Run

```
python3 -m rsvp "Some text to read." -w 300
cat article.txt | python3 -m rsvp -w 350
python3 -m rsvp --serve              # POST text to http://127.0.0.1:8766/say
python3 -m rsvp --serve --watch-lumo # also speak each finished Lumo desktop reply
curl -X POST --data-binary 'hello' http://127.0.0.1:8766/say
```

`rsvp/tray.py` (`rsvp-tray.service`) is a StatusNotifierItem tray icon: it shows
only while the bridge answers and exposes Pause/Play, Stop, Controls, Restart
and Quit. `rsvp/window.py` is the GTK4 control window (also in the app grid as
"RSVP Reader"): live word, progress, Pause/Play, Stop, Restart, WPM, voice and
volume. Volume is applied as a gain on the PCM blocks in `Player`, so it
changes mid-utterance; `POST /volume {"volume": 0..1}` sets it.

`--serve` also speaks MCP: `POST /mcp` (JSON-RPC 2.0) exposes a `speak` tool,
so an MCP client (Lumo desktop: add an HTTP server at
`http://127.0.0.1:8766/mcp`) gets a first-class way to read text aloud here.
`POST /say` remains the zero-ceremony path.

## How the sync works

- `rsvp/espeak.py` — ctypes wrapper over `libespeak-ng` in retrieval mode:
  returns int16 PCM **and** a `(text_position, audio_ms)` pair per spoken word.
- `rsvp/align.py` — maps those positions onto display tokens (byte offsets,
  off-by-one handled), interpolating marks the synthesizer skips (dashes, `...`).
- `rsvp/player.py` — streams PCM via `sounddevice` and reports the playhead
  derived from the device DAC clock (`stream.latency` + wall time), clamped to
  the buffer.
- `rsvp/view.py` — binary-searches the playhead into the token list and redraws
  only when the token changes.

The GTK window cannot poll fast enough to track the audio clock, so `GET /state`
also carries the token timeline (`tokens: [[word, start_ms], ...]`) and the
monotonic `stamp` of the snapshot. The window extrapolates elapsed time from
`stamp` on a 16 ms tick and picks the word with `current_word()`, while the
300 ms poll only resyncs; `DISPLAY_DELAY_MS` absorbs the player's small lead.

## Files

| File | Role |
|---|---|
| `rsvp/espeak.py` | `Espeak.synthesize(text, wpm) -> Synthesis(pcm, sample_rate, words)` |
| `rsvp/text.py` | `Token`, `tokenize(text)` with sentence/clause flags |
| `rsvp/align.py` | `align(tokens, word_events) -> list[float]` ms per token |
| `rsvp/speech.py` | `Speech.prepare(text, wpm) -> Utterance` |
| `rsvp/voice.py` | `Voice` backends: `PiperVoice` (piper .onnx + word alignments), `EspeakVoice`; `available_voices`, `make_voice` |
| `rsvp/stretch.py` | `TimeStretch` — librubberband time-stretch so piper reaches 900 wpm with word times scaled by the same ratio |
| `rsvp/player.py` | `Player.play(pcm, sample_rate, on_frame, stop_event)` |
| `rsvp/view.py` | `TerminalView` — pivot word, progress bar |
| `rsvp/speaker.py` | `Speaker` — text queue + worker (`say`, `run`, `stop`, `pause`, `resume`, `clear`, `set_volume`, `seek`, `snapshot`); emits utterance events |
| `rsvp/tray.py` | `Tray` — StatusNotifierItem tray icon + dbusmenu for the bridge |
| `rsvp/client.py` | `BridgeClient` — HTTP client + `systemctl` helper shared by tray and window |
| `rsvp/window.py` | `ControlWindow` — GTK4 control window (`Slider`, `current_word`) |
| `rsvp/server.py` | `Bridge` (routes), `make_handler`, `serve` — HTTP `GET /state`, `/voices`, `/events` (SSE), `POST /say`, `/config`, `/volume`, `/pause`, `/resume`, `/stop`, `/seek`, `/mcp` |
| `rsvp/mcp.py` | `McpHandler`, `handle_jsonrpc` — `initialize`, `tools/list`, `tools/call` (`speak`) |
| `rsvp/lumo.py` | `AtspiSource`, `latest_reply` — reads the Lumo desktop transcript via AT-SPI |
| `rsvp/watcher.py` | `LumoWatcher` — polls the transcript, speaks each finished reply once |
| `rsvp/__main__.py` | CLI entry |
| `tests/` | pytest: text, align, speech, voice, speaker, player, server, mcp, lumo, window |

`live-rsvp.html.bak` is the old deployed browser page (audio via
speechSynthesis + onboundary), kept for reference.

## Notes

- Voices are piper models in ~/.local/share/rsvp/voices (downloaded with
  `python3 -m piper.download_voices --download-dir ...`), with espeak as one
  fallback. Only a curated shortlist is offered (`_CURATED_VOICES` in
  `rsvp/voice.py`): cori, lessac, ryan, alan. Piper's length_scale saturates
  near 0.3 (~430 wpm), so faster rates time-stretch the PCM with librubberband
  and scale token times by the ratio.
- `pause_ms` (persisted, slider in the window, `POST /config`) inserts silence
  after sentence end (`pause_ms`) and clause end (half that) in `with_pauses()`;
  token times shift with the inserted samples so the display stays in sync.
  The effective wpm is therefore slightly below the wpm slider.
- The word timestamps assume espeak-ng reports `text_position` one byte past
  the word start (measured on 1.52); `align` tolerates both `start-1..end`.
