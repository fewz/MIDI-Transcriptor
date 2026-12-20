# MIDITranscriptor

Personal web app (runs on localhost): paste a YouTube link of a piano / "MIDI piano"
video, the app downloads the audio, transcribes it to MIDI on the GPU, shows a
piano-roll preview and offers the `.mid` file for download.

## Stack
- Python 3.11, virtual env in `.venv` (create with `py -3.11 -m venv .venv`).
- PyTorch with CUDA 12.6 wheels (GPU: RTX 2060 SUPER, 8 GB).
- Download: `yt-dlp` + `ffmpeg` (ffmpeg is installed system-wide).
- Transcription: ByteDance piano transcription (`piano_transcription_inference`).
  Its checkpoint lives in `models/` (gitignored); the library's own auto-download
  uses `wget`, which Windows does not have, so `backend/transcriber.py` downloads it.
- Backend: FastAPI (`backend/`). Frontend: one static page, plain HTML/JS (`frontend/`),
  piano-roll preview with `html-midi-player` from a CDN.
- YouTube requires a JavaScript runtime: `yt-dlp[default,deno]` installs Deno and
  `yt-dlp-ejs` into the venv. Without them some downloads fail with HTTP 403.
- If YouTube downloads start failing: `.venv\Scripts\python.exe -m pip install -U "yt-dlp[default,deno]"`.

## Layout
- `backend/` API, job queue, downloader, transcriber
- `frontend/` the single page
- `scripts/` command-line tools (`url_to_midi.py`)
- `tests/` pytest tests (no network, no GPU needed)
- `data/` downloads and results (gitignored)
- `models/` model checkpoints (gitignored)

## Run
```
.venv\Scripts\python.exe -m uvicorn backend.app:app --port 8000
```
then open http://localhost:8000

## Agent workflow
- Plans: `docs/plans/<slug>.md` · Design specs: `docs/design/<slug>.md`

| Area | Owner |
|---|---|
| `frontend/` styling, `docs/design/` | designer |
| `backend/`, `frontend/` logic, `scripts/`, `tests/` | engineer |

- The designer is needed only for new UI screens or a visual restyle of `frontend/`;
  it delivers a written spec (layout, colors, states) in `docs/design/`.
- Checking a change:
  - `.venv\Scripts\python.exe -m ruff check .`
  - `.venv\Scripts\python.exe -m pytest -q`
  - start the server (see Run) and confirm `GET /health` returns 200.
- Agents cannot verify: transcription quality by ear, real YouTube downloads
  (tests use generated audio and fakes).
- Never without asking the user: changing pinned torch/CUDA versions, deleting `data/`
  or `models/`, downloading more than one video in a run, commit and push.
