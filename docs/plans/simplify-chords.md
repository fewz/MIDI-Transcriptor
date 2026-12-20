# Simplify chords

## Goal
Make thick chords easier to play: a chord with many notes is cut down to a few.
Example: a 5-note right-hand chord C4-E4-G4-C5-E5 becomes C4-G4-E5 (keep 3) or C4-E5 (keep 2).

## Approach
- **Per hand.** Chords are grouped separately for the left and right hand, so the bass
  and the melody both survive. Merging hands first could keep only the lowest bass note
  and the top melody note, and the inner harmony of both hands would be gone.
- **A threshold, not "exactly 5".** Two numbers: chords with at least `min_notes` notes
  (default 5) keep `keep` notes (default 3, can be 2). Smaller chords are left alone.
- **Which notes stay:** always the lowest (bass) and the highest (melody, the notes
  listeners follow); for `keep` ≥ 3, inner notes evenly spaced between them.
- **Chord** = notes of one hand starting within `CHORD_WINDOW_S` (35 ms), the same
  grouping as hand separation (`hands.group_chords`).
- **Non-destructive.** It is an edit in the MIDI editor (undoable), on the selected notes,
  or all notes when nothing is selected. The original file is never changed; the result is
  saved as a version like any other edit.

## Parts
- `backend/simplify.py`: `simplify(notes, labels, min_notes, keep) -> list[int]` indices
  of the notes to keep. Pure function, tested in `tests/test_simplify.py`.
- `POST /api/simplify` in `backend/app.py`: notes JSON + the two numbers in, indices to keep out.
  The editor already holds the notes; the server only decides.
- Editor: "Sederhanakan…" toolbar button and dialog with the two numbers; applies
  the result with `commit()` (one undo step) and reports how many notes were removed.

## Risks / limits
- Rolled chords or arpeggios slower than 35 ms are not one chord, so they are not simplified.
- Keeping 2 notes can lose whether a chord is major or minor; that is why the default is 3.
- Musical quality can only be judged by ear.
