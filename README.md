# MIDITranscriptor

A personal web app that runs on your own computer (localhost). Paste a YouTube link of a
piano / "MIDI piano" video. The app downloads the audio, transcribes it to MIDI on the GPU
(notes, velocity, sustain pedal), shows a piano-roll preview and lets you download the
`.mid` file.

Splitting the notes into right and left hand is available from the command line. It is not
in the web app yet.

## Requirements

- Windows with an NVIDIA GPU (developed on an RTX 2060 SUPER, 8 GB). It also runs on the
  CPU, much slower.
- Python 3.11
- ffmpeg on the `PATH`

## Setup (once)

```powershell
cd C:\Projects\MIDITranscriptor
py -3.11 -m venv .venv
.venv\Scripts\python.exe -m pip install torch --index-url https://download.pytorch.org/whl/cu126
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

The transcription model (~170 MB) downloads into `models\` the first time you transcribe.

## Run the web app

```powershell
cd C:\Projects\MIDITranscriptor
.venv\Scripts\python.exe -m uvicorn backend.app:app --port 8000
```

1. Open http://localhost:8000 in any browser.
2. Paste a YouTube link and click **Transkripsi**.
3. When it is done, listen in the player and click **Unduh .mid** to download.

- Keep the PowerShell window open while you use the app. Press `Ctrl+C` to stop it.
- **Potong bagian video** (optional) trims the start/end, for example an intro without piano.
- "Port 8000 is already in use" means a server is already running. Use that one, or start
  another with `--port 8001` and open http://localhost:8001.
- Results are kept in `data\jobs\<job id>\` (`result.mid`), so the history survives a restart.

## Command-line tools

Transcribe one link (or a local audio file) without the web app. The result goes to `data\cli\`:

```powershell
.venv\Scripts\python.exe scripts\url_to_midi.py "https://www.youtube.com/watch?v=..."
```

Split a transcribed MIDI into right and left hand. It writes a 2-track MIDI
("Right Hand", "Left Hand") next to the input, as `result_hands.mid`:

```powershell
# hands from the video's colours, if the video has them; otherwise the rules decide
.venv\Scripts\python.exe scripts\separate_hands.py data\jobs\<job id>\result.mid --video "https://www.youtube.com/watch?v=..."

# rules only: max 5 keys per hand, hand span, right above left, continuity
.venv\Scripts\python.exe scripts\separate_hands.py data\jobs\<job id>\result.mid
```

- `--start 12.5`: the audio was trimmed to start at 12.5 s of the video.
- `--debug data\cli\debug`: also saves a picture of the detected keyboard and a piano roll
  coloured by hand.
- `--eval truth.mid`: measures accuracy against a MIDI whose hands are already on two tracks.

## Troubleshooting

- **Download fails with HTTP 403:** YouTube changed something. Update yt-dlp (it also
  installs Deno, the JavaScript runtime YouTube now requires):
  ```powershell
  .venv\Scripts\python.exe -m pip install -U "yt-dlp[default,deno]"
  ```
- **Transcription is slow:** check that the GPU is used:
  ```powershell
  .venv\Scripts\python.exe -c "import torch; print(torch.cuda.is_available())"
  ```
  `False` means PyTorch was installed without CUDA. Reinstall it with the `--index-url` line
  from Setup.

## Development

```powershell
.venv\Scripts\python.exe -m ruff check .
.venv\Scripts\python.exe -m pytest -q
```

The tests need no network and no GPU: they use generated audio, generated piano videos
and fakes.

| Folder | What is in it |
|---|---|
| `backend/` | API (`app.py`), job queue, downloader, transcriber, hand separation |
| `frontend/` | the web page (plain HTML/JS) |
| `scripts/` | command-line tools |
| `tests/` | pytest tests |
| `docs/plans/` | feature plans |
| `data/`, `models/` | downloads, results and the model checkpoint (not in git) |

## Note

Downloading from YouTube is against YouTube's terms of service. This app is for personal
use; do not share the MIDI files of other people's arrangements. Many creators sell or share
their original MIDI, which is always more accurate than a transcription.
