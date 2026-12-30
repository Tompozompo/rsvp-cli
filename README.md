# rsvp

RSVP speed reader with synced speech. Shows one word at a time, pivot-aligned,
while a voice reads it. Word timestamps come from the synthesizer with the PCM,
and the audio clock drives the display. No timer interpolation.

Ships as a terminal reader, an HTTP bridge, a GTK4 control window, and a tray icon.

## Install

Linux, Python 3.12+.

```
sudo apt install libespeak-ng1 librubberband3 python3-gi python3-gi-cairo gir1.2-gtk-4.0 python3-dbus
pip install numpy sounddevice piper-tts dbus-python
git clone https://github.com/tompozompo/rsvp-cli && cd rsvp-cli
```

Piper voices go in `~/.local/share/rsvp/voices`:

```
python3 -m piper.download_voices --download-dir ~/.local/share/rsvp/voices en_GB-cori-high
```

Only four models appear in the picker (`_CURATED_VOICES`): cori, lessac, ryan,
alan. espeak-ng is the always-available fallback.

## Run

```
python3 -m rsvp "Some text to read." -w 300
cat article.txt | python3 -m rsvp -w 350
python3 -m rsvp --list-voices
python3 -m rsvp --serve              # POST to http://127.0.0.1:8766/say
python3 -m rsvp --serve --watch-lumo # also speak finished Lumo desktop replies
curl -X POST --data-binary 'hello' http://127.0.0.1:8766/say
```

MCP: `POST /mcp` (JSON-RPC 2.0) exposes a `speak` tool. Add
`http://127.0.0.1:8766/mcp` as an HTTP server in an MCP client.

As systemd user units (fix the paths in the `deploy-*` files first):

```
cp deploy-rsvp-serve.service deploy-rsvp-tray.service ~/.config/systemd/user/
systemctl --user enable --now rsvp-serve rsvp-tray
```

## Controls

- `rsvp/tray.py` (`rsvp-tray.service`): StatusNotifierItem icon, visible while
  the bridge answers. Menu: Pause/Play, Stop, Controls, Restart, Quit.
- `rsvp/window.py`: GTK4 control window, also in the app grid as "RSVP Reader"
  (`deploy-rsvp-window.desktop`). Live word, progress, transport buttons, WPM
  slider, punctuation pause slider, volume, voice picker.
- Keys: space play/pause, `p`/`n` previous/next sentence, `r` restart utterance,
  `m` mute.
- Settings (`wpm`, `voice`, `volume`, `pause_ms`) persist in
  `~/.local/share/rsvp/config.json`. Set them from the window or:
  `curl -X POST -H 'Content-Type: application/json' -d '{"wpm": 450}' http://127.0.0.1:8766/config`
- Volume is a per-block gain in `Player`, so it changes mid-utterance.
  `POST /volume {"volume": 0..1}`.

## Sync

- Word timestamps come from the synthesizer with the PCM: espeak-ng reports
  `(text_position, audio_ms)` per word; piper reports phoneme alignments.
- `rsvp/align.py` maps espeak byte offsets onto display tokens, interpolating
  marks the synthesizer skips (dashes, `...`).
- `rsvp/player.py` streams PCM via sounddevice and reports the playhead from
  the device DAC clock, clamped to the buffer.
- `GET /state` carries the token timeline (`tokens: [[word, start_ms], ...]`)
  and the monotonic `stamp`. The window extrapolates elapsed from `stamp` on a
  16 ms tick and picks the word by bisect; the 300 ms poll only resyncs.
  `DISPLAY_DELAY_MS` absorbs the player's small lead.

## Files

| File | Role |
|---|---|
| `rsvp/espeak.py` | `Espeak.synthesize(text, wpm) -> Synthesis(pcm, sample_rate, words)` |
| `rsvp/text.py` | `Token`, `tokenize(text)` with sentence/clause flags, `pivot_index` |
| `rsvp/align.py` | `align(tokens, word_events) -> list[float]` ms per token |
| `rsvp/speech.py` | `Speech.prepare(text, wpm, pause_ms) -> Utterance`; `with_pauses` |
| `rsvp/voice.py` | `PiperVoice`, `EspeakVoice`, `available_voices`, `make_voice` |
| `rsvp/stretch.py` | `TimeStretch`: librubberband time-stretch, pitch preserved |
| `rsvp/player.py` | `Player.play(pcm, sample_rate, on_frame, stop_event, ...)` |
| `rsvp/view.py` | `TerminalView`: pivot word, progress bar |
| `rsvp/speaker.py` | `Speaker`: queue + worker; `say`, `run`, `stop`, `pause`, `resume`, `clear`, `set_voice`, `set_volume`, `seek`, `snapshot` |
| `rsvp/server.py` | `Bridge`, `make_handler`, `serve`: `GET /state`, `/voices`, `/events` (SSE); `POST /say`, `/config`, `/volume`, `/pause`, `/resume`, `/stop`, `/seek`, `/mcp` |
| `rsvp/client.py` | `BridgeClient`, `systemctl` (shared by tray and window) |
| `rsvp/tray.py` | `Tray`: SNI icon + dbusmenu |
| `rsvp/window.py` | `ControlWindow`, `Slider`, `current_word` |
| `rsvp/config.py` | `Settings`: JSON config load/save |
| `rsvp/mcp.py` | `McpHandler`, `handle_jsonrpc`: `initialize`, `tools/list`, `tools/call` (`speak`) |
| `rsvp/lumo.py` | `AtspiSource`, `latest_reply`: Lumo desktop transcript via AT-SPI |
| `rsvp/watcher.py` | `LumoWatcher`: speaks each finished reply once |
| `rsvp/__main__.py` | CLI entry |
| `tests/` | pytest |

## Notes

- Piper's `length_scale` saturates near 0.3 (~430 wpm). Faster rates stretch
  the PCM with librubberband and scale token times by the same ratio, so the
  900 wpm ceiling holds with sync intact.
- `pause_ms` inserts silence after sentence end (`pause_ms`) and clause end
  (half) in `with_pauses()`. Token times shift with the inserted samples, so
  sync holds. Effective wpm is slightly below the slider.
- espeak-ng 1.52 reports `text_position` one byte past the word start; `align`
  tolerates `start-1..end`.
- Voice switch loads the model on a background thread and re-synthesizes from
  the current word; `/state` shows `loading`, `playing`, `synthesizing`.
