# Note durations and hands from the video (in the pipeline)

Continues [hand-separation.md](hand-separation.md) (steps 3-5 there are done here) and
[key-press-durations.md](key-press-durations.md) (the pedal rule becomes the fallback).

## Goal
For "falling notes" piano videos, each note's **key-press duration** comes from the video
(how long the key stays lit / the bar keeps crossing the hit line), and the **hand** from the
video colours, both from one video download and one pass over the frames. Every job then gets:
- `result.mid`: 2 tracks (Right Hand / Left Hand), key-press durations, sustain pedal;
- `result_single.mid`: the same notes in 1 track;
- `result_sound.mid`: the model output, untouched (as now).
When the video cannot be read, durations come from the pedal rule and hands from the
physical rules, as now. The video never makes a job fail.

## Why from the video
- In these videos the bars and lit keys are drawn from the original MIDI: their length *is*
  the key-press duration. Under the pedal the audio has no trace of the key going up, so the
  rule can only guess.
- `video_hands.py` already finds the keyboard, reads every frame (`pressed[frame, key]`,
  `line[frame, x]`), learns the audio/video offset and the pitch -> x mapping. It reads only
  the first 0.25 s of each note (for its colour); durations need the rest of the run.

## Approach

### Reading a duration (per audio note)
1. Use the channel that won the sync for this video (lit keys or falling notes at the hit
   line), at the note's key / x position.
2. Start at the note's onset in video time (`onset + offset + lead`). The key must be lit
   there, otherwise the duration is unknown for this note.
3. Count lit frames forward. Allow a 1-frame gap (flicker, compression). Stop at:
   - the key going dark;
   - the next audio onset of the same pitch (minus one frame). Videos often draw two strikes
     as one solid bar: if the run reaches that onset, the note ends there and is marked
     "merged" (lower confidence);
   - a clear hue jump on the same key (the other hand takes it over).
   - Example: lit for 18 frames at 30 fps -> 0.60 s.
4. Confidence 0..1: lower when the run was merged, when the colour was unclear, or when the
   run is 1-2 frames long.

### Combining with the audio (in `keypress.py`)
| Case | Duration |
|---|---|
| Video duration with confidence >= 0.5 | video, clamped to [0.05 s, sound duration + 0.1 s] |
| Otherwise | the pedal rule, as now |
- Always cut before the next strike of the same key.
- Why clamp to the sound duration: the damper stops the sound when the key goes up, so a key
  cannot be held much longer than its note sounds. A longer video run means the reading went
  wrong (glow, a neighbouring bar).
- The audio keeps deciding which notes exist, their onsets, velocity and pedal.

### Order in a job
1. Download audio -> transcribe -> `result_sound.mid` (as now).
2. New stage "Membaca video": download the video (<= 480p, video only), `analyse()` on the
   sound notes -> hand hints + durations. On any failure: no hints, no durations, continue.
3. Key-press durations (video first, then the rule) -> notes for the next step.
4. Hand split on the key-press notes (`hands.separate`, with the hints).
   - Why after the durations: the hand rules count keys held at once (max 5 per hand); the
     pedal-long notes look like too many keys held.
5. Write `result.mid` (2 tracks), `result_single.mid`, keep `result_sound.mid`.
- The video stays in the job folder (`video.mp4`, ~10-20 MB per song) like `audio.flac`, so
  "Transkripsi ulang" redoes everything without downloading.
- Expected extra time: video download + one pass over the frames, ~20-40 s per song
  (measured in step 4).

### Job info shown in the history
- `hand_source`: "warna video" / "aturan", with the reason when the video was not used
  (`VideoHandsResult.message`).
- `video_duration_notes`: e.g. "durasi dari video: 1320 dari 1500 not".

### Old jobs
No audio and no video kept: they get rules only (pedal rule + hand rules) the first time
their MIDI is requested, and can only use the video after a new transcription.

## Parts and how they connect
- `backend/video_hands.py`
  - `note_durations_keys(notes, ch, fps, dt, octave)` and
    `note_durations_line(notes, s, dt, a, b)`: per note duration (nan if unknown) + confidence.
  - `analyse()` returns them too: `VideoHandsResult.durations: dict[int, (seconds, conf)]`.
- `backend/keypress.py`: `to_key_press(notes, ccs, video=None)` uses video durations first;
  keeps the input order so note indices match `analyse()`.
- `backend/pipeline.py` (new): `finish_midi(sound_path, out_dir, video_path, start_s) -> info`:
  steps 2-5 above, used by jobs and by the CLI (one place for the order).
- `backend/jobs.py`: new status `reading_video` ("Membaca video"); download the video after
  the audio; keep it; rerun uses the kept video; new job fields `hand_source`,
  `hand_message`, `video_duration_notes`, `left_count`, `right_count`.
- `backend/app.py`: `GET /api/jobs/{id}/midi?variant=keys|single|sound` (default `keys` =
  2 tracks).
- `frontend/`
  - "Unduh .mid" (2 tangan, default) + a small "lainnya" menu: "1 track", "asli (bunyi)".
    Why a menu: three equal buttons crowd the header; the 2-hand file is what most people want.
  - Legend under the preview: colour per hand with counts, and the source line ("Tangan:
    warna video · Durasi: video untuk 1320/1500 not").
  - The falling view already colours by track (blue / green), so the hands show at once.
- `scripts/url_to_midi.py`: also downloads the video (`--no-video` to skip) and writes all
  three files. `scripts/separate_hands.py`: also reports video durations.
- `tests/video_fixtures.py`: generated videos draw notes with known durations, including a
  repeated note drawn as one bar and a key hidden for a while.
- `tests/test_video_hands.py`: durations read within 1-2 frames; merged repeat cut at the
  next onset; hidden key -> unknown. `tests/test_keypress.py`: video first, rule fallback,
  clamping. `tests/test_backend.py`: job stages with a fake video analyser; video failure
  still gives a done job.

## Design needed?
No new screen: a legend line, a small menu next to the download button, in the existing
style.

## Steps
1. [x] Durations in `video_hands.py` + generated-video tests
2. [x] `keypress.py` video-first + `pipeline.py` + tests
3. [x] Jobs (stage, keep video, rerun), API variants, CLI + tests
4. [ ] Real videos (checkpoint): your 2-3 coloured videos from different channels + 1 without
   colours (and, if you have one, a video whose original MIDI you have: it measures accuracy
   exactly). I show per video: keyboard found, offset, hand source, how many notes got a
   video duration, and the falling view next to the video; you look, I tune.
   Downloading more than one video is a step I ask you about first (CLAUDE.md).
5. [x] Frontend: download menu, legend, source line
6. [x] verify: ruff, pytest, `/health`, browser (a coloured and a non-coloured job, rerun)

## Results so far
- Generated videos (tests): durations within 2 frames for >= 95 % of the notes, from the lit
  keys and from the falling bars (mean error +8 ms, max 27 ms).
- End to end with the real model (generated tones that ring 1.2 s past the key-up + a
  matching generated video, "Transkripsi ulang"): 29 of 33 notes found by the model, hands
  29/29 right, durations from the video for 29 of 30 notes; duration error median 663 ms
  (model) -> 24 ms (result).
- Old jobs: converted on first open to 2 tracks with the rules (City Ruins: 864 right / 636 left).

## Risks and open questions
- Effects (glow, particles, a key that fades out slowly) can make a key look lit longer:
  the clamp to the sound duration limits the damage; tuned in step 4.
- Videos that draw repeated strikes as one bar: cut at the next audio onset, which is right
  as long as the audio found that onset.
- Filmed pianos without an overlay, or keys hidden by hands: those notes use the rule.
- If the sync is off by a frame or two, every duration shifts by ~33-66 ms at the ends;
  fine for display, noticeable only in very fast passages.
- More disk per job (~10-20 MB video); `data/` is gitignored, nothing to commit.
- No new dependency: `opencv-python-headless` is already in `requirements.txt`.
- Open: keep the video forever, or delete it after N days to save disk? (default: keep, like
  the audio)
