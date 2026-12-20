# Key-press durations (short bars instead of pedal-long bars)

## Goal
The MIDI shows how long each key is **held**, not how long it **sounds**, so the falling
notes and the downloaded `.mid` look like a Synthesia tutorial. The sound stays the same:
the sustain pedal (CC64) stays in the file, and the browser playback still sounds sustained.

## Why it is needed (measured)
- The ByteDance model is trained on how long a note sounds; with the pedal down that is
  until the pedal comes up.
- City Ruins (1500 notes): median 1.30 s, 66 % > 1 s, 56 % of the notes end within 0.15 s
  of a pedal release, 15 notes cut at the library's 6 s limit.
- Kainé Salvation (little pedal): median 0.09 s. The long bars follow the pedal.
- The real release under the pedal makes no sound, so it cannot be read from the audio:
  every rule below is an estimate.

## Approach

### Which notes are changed
Only notes that are **pedal-extended**: the pedal is down at the note's offset, or the note
ends within 0.15 s after a pedal release. Every other note keeps the model's offset (with no
pedal the sound stops when the key goes up, so that offset is already right).

### Where a pedal-extended note now ends
`new_end = min(old_end, first of:)`
1. the next onset of the **same pitch** (a key must go up before it is struck again);
2. the next onset in the **same voice**: the first later note (starting at least 50 ms after
   this one) within ±12 semitones of this pitch. Example: melody E5 → D5 → C5 under the pedal,
   each note ends where the next starts (legato), instead of all ringing to the pedal-up.
- Never shorter than 0.10 s, never longer than before.
- Why "±12 semitones" and not hands: the hand split (`hands.py`) is not in the pipeline yet,
  and it uses the held notes itself (max 5 keys per hand), so it works better on the shortened
  notes. Once both are in, the voice rule can use "next note in the same hand" (later step,
  not in this plan).
- Known weak spot: a bass note really held under a left-hand pattern (bass C2, then G2-C3-E3
  arpeggio) gets cut at G2. The numbers (±12, 50 ms, 0.10 s) are constants at the top of the
  module, to tune by ear.

### Files per job
- `result_sound.mid`: the model's output, untouched (sound durations).
- `result.mid`: key-press durations + the same CC64 pedal. Everything else (download, the
  falling view, the piano roll, later the hand split) uses this one.
- Why keep both: the original is the only copy of what the model heard; the rule can be
  re-run on it after tuning without transcribing again.

### Playback in the browser
- The magenta player ignores CC64, so with short notes it would sound dry.
- The player loads `result_sound.mid` (sounds like before); the falling view and the piano
  roll load `result.mid`. Start times are identical, so they stay in sync.
- Why not apply the pedal in JavaScript: html-midi-player bundles its own copy of magenta,
  and passing it a NoteSequence built by the global copy is fragile; a second URL is simple.

### Old jobs
The first time an old job's MIDI is requested, its `result.mid` is renamed to
`result_sound.mid` and the key-press version is written. No re-transcription.

## Parts and how they connect
- `backend/keypress.py` (new): `to_key_press(notes, ccs) -> notes` (pure function, the rules)
  and `make_key_press_midi(sound_path, out_path) -> stats`; reads with `hands.read_midi`,
  writes a single-track MIDI with notes + CC64.
- `backend/transcriber.py`: write the model output to `result_sound.mid`, then call
  `make_key_press_midi` to write `result.mid`.
- `backend/jobs.py`: `sound_midi_path(job_id)`; `ensure_key_press(job_id)` for old jobs.
- `backend/app.py`: `GET /api/jobs/{id}/midi?variant=keys|sound` (default `keys`).
- `frontend/app.js`: player `src` = `?variant=sound`, visualizer = default.
- `frontend/falling.js`: load notes from its own URL (`core.urlToNoteSequence`) instead of
  `player.noteSequence`.
- `scripts/url_to_midi.py`: writes both files (`out.mid` and `out_sound.mid`).
- `scripts/key_press.py` (new): `in.mid -o out.mid`, prints duration stats before/after, to
  tune the constants on existing jobs.
- `tests/test_keypress.py` (new): the rules on hand-made notes (pedal / no pedal, same
  pitch, melody legato, minimum length, far-apart voices untouched) + API `variant` test.

## Design needed?
No: no new screen; the bars just get shorter.

## Steps
1. [x] `backend/keypress.py` + tests
2. [x] Transcriber and CLI write both files; old jobs converted on request; API `variant`
3. [x] Frontend: player on the sound version, views on the key-press version, two downloads
4. [ ] Run `scripts/key_press.py` on the existing jobs, compare stats, check City Ruins in the
   browser (checkpoint: you listen and look, I tune the constants from your notes)
   - stats done: City Ruins median 1.30 -> 0.61 s (>1 s: 66 % -> 15 %),
     Kainé Salvation 1.14 -> 0.30 s (52 % -> 16 %). Waiting for the user's check.
5. [x] verify: ruff, pytest, `/health`, browser (no console errors, playback in sync)

## Risks and open questions
- It is a guess: some notes will be cut too early (held bass) or too late (staccato under
  the pedal with no next note nearby). Only checkable by eye and ear, by you.
- A MIDI played without pedal support (some apps ignore CC64) will now sound dry; with
  pedal support (Synthesia, DAWs) it sounds as before.
- The model's offsets without pedal are also a bit late (piano decay); not touched here.
- Decided: two download buttons, "Unduh .mid" (key-press + pedal) and "Unduh asli"
  (`?variant=sound`, file name ends in " (asli).mid").
