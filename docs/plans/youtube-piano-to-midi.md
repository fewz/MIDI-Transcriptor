# YouTube piano video to MIDI

## Goal
A personal localhost web app: paste a YouTube link of a piano / "MIDI piano" video,
get a `.mid` file (notes, velocity, sustain pedal) with a piano-roll preview.

## Approach
Transcribe from the **audio**, not the video picture: audio gives velocity and pedal,
works for every channel's visual style, and these videos usually have clean,
MIDI-rendered piano audio. Reading the falling notes from the video is a possible
phase 2 (left/right hand split).

## Parts and how they connect
- `backend/downloader.py`: yt-dlp + ffmpeg, URL -> 16 kHz mono WAV + video title
- `backend/transcriber.py`: ByteDance piano transcription on CUDA, WAV -> MIDI
- `backend/jobs.py`: one background worker (one GPU), job status and progress
- `backend/app.py`: FastAPI, `POST /api/jobs`, `GET /api/jobs[/{id}]`, `GET /api/jobs/{id}/midi`
- `frontend/index.html`: URL form, progress, history, piano-roll preview, download
- `scripts/url_to_midi.py`: command-line version, for the feasibility test

## Design needed?
No separate designer pass: one simple page for personal use.

## Steps
1. [x] Project setup, CLAUDE.md, first commit
2. [x] Install torch (cu126) and libraries
3. [ ] Command-line test `URL -> .mid` on 2-3 user videos; user listens (checkpoint)
4. [x] Backend API with job queue
5. [x] Web page with preview and download
6. [x] Options: trim start/end, file name from title
7. [x] verify: ruff, pytest, server `/health`, end-to-end run in the browser

## Risks and open questions
- PyTorch + CUDA install on Windows.
- yt-dlp breaks when YouTube changes; fix with `pip install -U yt-dlp`.
- Downloading breaks YouTube's ToS; personal use only, results not redistributed.
- Transcription is not 100%: occasional wrong or missing notes.
- Transkun as an alternative model if ByteDance quality is not enough.
