# Left / right hand separation

## Goal
Every transcription also gets a MIDI file with two tracks, "Right Hand" and "Left Hand",
and the piano roll shows the two hands in two colours.
- If the video colours the two hands differently, the hands come from those colours.
- If not (no colours, one colour, or no visible keyboard), the hands come from the
  physical rules (5 fingers per hand, hand span, right above left, continuity).

## Approach

### Notes still come from the audio
The audio transcription stays the source of notes, timing, velocity and pedal. The video
only answers one question per note: "which hand's colour is on this key at this moment?"
Why: audio is already accurate for notes; reading only a colour per note is far simpler and
more robust than transcribing the whole video.

### A. Video colours (used first)
1. Download the video stream too (video only, at most 480p, same trim as the audio).
   480p is enough to see key colours and keeps the download small.
2. Find the keyboard: build a median frame (removes moving notes and particles), find the
   band near the bottom with the white/black key pattern, find the white-key edges and the
   groups of 2 and 3 black keys, and map each x position to a MIDI key. Works for 88-key and
   cropped keyboards.
3. For every frame, read the colour of each key (the key itself lights up in most videos) and
   of a thin strip just above the keyboard (where falling notes land), compared with the key's
   unpressed colour in the median frame.
4. Sync: estimate the audio/video offset (usually tens of ms) by matching the audio note
   onsets with the moments keys change colour.
5. For each transcribed note, take the colour at its key around its onset.
6. Decide whether the video has hand colours: cluster the note colours by hue. Two clear
   clusters (hues far apart, both used by a fair share of notes) = colours detected. The
   cluster whose notes are higher on average is the right hand.

### B. Physical rules (fallback, the user's method extended)
| Rule | Kind | Example |
|---|---|---|
| Max 5 keys held per hand | strong cost | 7 notes at once: at least 2 go to the other hand |
| Hand span ~ 1 octave + 2 (about 14-16 semitones) | strong cost | C3 + G5 together: two hands |
| Right hand above left hand | cost on crossing | E5 + C3: E5 right, C3 left |
| Continuity: no jumps without reason | cost on distance from the hand's position | descending melody to C4 stays right |
| Register prior: right tends to be above ~C4 | small cost | a lone C2 goes left |

Notes starting within ~30 ms are one group (a chord). Candidates per group are the splits of its
pitches (lowest k left, rest right). Beam search (~64 states, each holding the hands' held notes
and positions) picks the lowest total cost over the whole song.

### How A and B fit together
- Colours detected: each note with a clear colour is fixed to that hand. Notes whose colour is
  unclear (very short notes, particles covering the key) are filled in by the rules, with the
  coloured notes as anchors.
- Colours not detected: rules only.
- The job shows which source was used: "warna video" or "aturan".

### Output
`result_hands.mid`: track 1 Right Hand, track 2 Left Hand, sustain pedal copied to both tracks.
The original single-track `result.mid` stays.

### Changes found while building (step 3)
- The falling notes are drawn by a program and need not line up with a filmed keyboard,
  so their pitch -> x mapping and the audio/video offset are learned from the data
  (RANSAC on "note reaches the hit line" events vs audio onsets). Lit keys of a detected
  keyboard are a second way; the one matching more notes wins.
- Many videos stop the falling notes above the keys (a dark gap): the hit line is found
  per video. Filmed pianos need a slight curve for key positions (lens distortion).
- Matches are counted above chance, so noise and sparkles cannot pass as a match.
- First real video (Kaine Salvation, filmed piano + overlay): colours found (green right,
  blue left), 958 of 982 notes hinted; the rules alone agree on 98.2 % of the notes.

## Parts and how they connect
- `backend/downloader.py`: add `download_video(url, out_dir, start_s, end_s)` (video only, <=480p)
- `backend/video_hands.py` (new): keyboard detection, per-key colour sampling, sync, colour
  clustering; returns per-note hand hints (or "no colours")
- `backend/hands.py` (new): read notes/pedal from MIDI, rules + beam search (accepts hints),
  write the 2-track MIDI
- `backend/jobs.py`: new stage "membaca video" after transcription; store `hand_source`,
  `left_count`, `right_count`; if the video part fails, fall back to rules, never fail the job
- `backend/app.py`: `GET /api/jobs/{id}/midi?tracks=hands|single` (default `hands`); old jobs
  get rules-only separation on first request (their video was never downloaded)
- `frontend/`: two colours in the piano roll (`rect.note[data-instrument="..."]`), legend with
  counts and source, buttons "Unduh .mid (2 tangan)" and "Unduh .mid (1 track)"
- `scripts/separate_hands.py` (new): MIDI (+ optional video) -> 2-track MIDI; `--eval truth.mid`
  measures accuracy against a MIDI with known hands
- `tests/test_hands.py`, `tests/test_video_hands.py` (new): the video tests use small videos
  generated with OpenCV (drawn keyboard, keys lit in two colours), so no download is needed
- New dependency: `opencv-python-headless`

## Design needed?
No: two colours, a legend and a second download button in the existing style.

## Steps
1. [x] `backend/hands.py` (rules + beam search, with hints) + tests
2. [x] `backend/video_hands.py` + `download_video` + tests on generated videos
(Steps 3-6 continue in video-durations-and-hands.md, together with durations from the video;
4-6 are done there, 3 is its step 4.)
3. [ ] Try on the user's videos (coloured and not coloured); check the keyboard detection,
       the colour decision and the split by eye; tune (checkpoint: show the user the results)
4. [ ] Integrate in jobs and API, including old jobs
5. [ ] Frontend: colours, legend, source, two download buttons
6. [ ] verify: ruff, pytest, server `/health`, a coloured and a non-coloured video in the browser

## Risks and open questions
- Keyboard detection is the most fragile part: unusual styles (keyboard at the top, perspective
  camera of a real piano, very dark themes) may not be found; those videos fall back to rules.
  A manual calibration screen could be added later if this happens often.
- Videos where pressed keys do not light up and notes do not reach the keyboard line give no
  colour; they fall back to rules.
- Colours that also appear elsewhere (a background in the same hue) could be misread; comparing
  against the unpressed key colour limits this.
- Extra time per song: video download plus reading frames, roughly 20-40 s more (to be measured).
- Rules alone will often be wrong on hand crossings and on the left hand taking the melody.
- Accuracy can be measured exactly only with MIDI files whose hands are known; otherwise by eye.
- Needed from the user: 2-3 links of coloured videos from different channels and 1 without
  colours, for step 3.
