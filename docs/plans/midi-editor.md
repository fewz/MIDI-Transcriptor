# MIDI editor

## Goal
A new page, `/editor.html?job=<id>`, where the user edits the notes of a transcription (or of
an uploaded `.mid`) in a Synthesia-style view, and saves the result under a new name. The
original files are never changed.

Must have (agreed with the user):
- Select, delete, lengthen / shorten, move (pitch and time), copy, cut, paste notes.
- Switch hand: left <-> right (the colour follows).
- Undo / redo.
- Save as: a new file; the original stays.
- Upload a `.mid` from the computer and edit it.
- Synthesia look: keyboard at the bottom, notes as vertical bars above it, time going up.
  Not a horizontal piano roll.

Not in scope (agreed): snap to grid, editing the pedal, editing the `sound` / `single` variants.

Proposed in this plan (not asked for, see "Open questions"): add a note by double-click,
"Save" (overwrite) for a version that is already a copy.

## Approach

### 1. The editor reuses the look of the existing Synthesia view
`frontend/falling.js` already draws notes falling onto a keyboard, with the hand colours
(right green, left blue) and a keyboard fitted to the notes used.
- The key layout (`layout()`), colours and keyboard drawing move into a small shared file,
  `frontend/keyboard.js`, used by both `falling.js` and the editor.
  Why: the editor then looks exactly like the preview the user already knows, and a colour or
  key-size change is made once. The playback-sync code (magenta patch, `time()`) stays in
  `falling.js`; the editor does not need it.
- The editor is its own canvas class in `frontend/editor.js` (drawing + mouse/keyboard input).
  Why: the preview is an animation that follows the player; the editor is a still view the user
  scrolls through and clicks on. Mixing both into one class would make both harder to change.

Geometry of the editor view:
- x = pitch (keys of the keyboard, same as the preview), y = time; later is higher up.
- A note is a bar: bottom edge = start, top edge = end (like a Synthesia note just landing).
- The time at the keyboard line is the "playhead". Mouse wheel scrolls time, Ctrl + wheel zooms
  (seconds visible), same gestures as the preview.
- A thin time ruler on the left (seconds, mm:ss.s) so positions can be read.

Honest limit of this view for editing: the screen is wider than tall, so fewer seconds are
visible at once than in a horizontal piano roll. Zoom covers this; it is not a reason to change
the view.

### 2. Python reads and writes the MIDI; the browser works on JSON
- The browser never parses or writes MIDI files.
  Why: `backend/hands.py` already has `read_midi`, `read_hand_tracks` and `write_hands_midi`.
  Reusing them keeps every saved file in exactly the format of `result.mid` (track 1 Right Hand,
  track 2 Left Hand, pedal copied to both), and all of it is testable with pytest.
- Note JSON: `{"pitch": 60, "start": 1.234, "end": 1.876, "velocity": 80, "hand": "R"}`.
  The pedal (control changes) is sent along read-only and written back unchanged.

### 3. Files and versions
```
data/jobs/<id>/result.mid            original transcription (keys variant) - never written by the editor
data/jobs/<id>/original_upload.mid   for uploads: the file as uploaded, byte for byte
data/jobs/<id>/versions/<name>.mid   every "Save as"
```
- Version names: letters, digits, space, `-`, `_`, at most 60 characters; stored as typed
  (filename-safe). An existing name is refused with 409, never overwritten silently.
- The original can always be opened again in the editor; it never changes.
- Saved timing: seconds as edited, written at a fixed 120 bpm like the transcriptions.
  Consequence for uploads: the tempo / time signature of an uploaded file is not kept
  (the sound and timing are). Fine for this app; noted as a risk.

### 4. Upload
- `POST /api/uploads` with the raw file as the body (`Content-Type: audio/midi`,
  filename in the `X-Filename` header), at most 5 MB.
  Why raw body and not a form upload: FastAPI form uploads need the extra package
  `python-multipart`; a raw body needs nothing new.
- The upload becomes a job with `source="upload"` and status done, so it appears in the job list
  on the main page and gets the same preview, download and editor link. It is never queued and
  cannot be retranscribed (there is no audio).
- Hands of an uploaded file:
  - exactly 2 tracks with notes: use them as the hands (`read_hand_tracks`, which also looks at
    track names like "left" / "kiri");
  - 1 track, or 3 or more: merge all notes and split them with the physical rules
    (`hands.separate`);
  - the job's `hand_message` says which was used, like for transcriptions.
- Not a MIDI file, or no notes: 400 with a clear Indonesian message.

### 5. Editing in the page
| Action | Input |
|---|---|
| Select | click a note; Shift+click adds/removes; drag on empty space = selection box |
| Select all | `Ctrl+A` |
| Delete | `Delete` / `Backspace` |
| Lengthen / shorten | drag the top edge (end) or bottom edge (start) of a note; applies to all selected notes |
| Move | drag the body: left/right = pitch (snaps to keys), up/down = time; `←/→` = 1 semitone, `↑/↓` = 10 ms (Shift: 100 ms) |
| Copy / Cut / Paste | `Ctrl+C` / `Ctrl+X` / `Ctrl+V`: pasted notes start at the playhead, keep their pitches, hands and spacing, and become the selection |
| Switch hand | `H` or the "Kiri ↔ Kanan" button, on the selection |
| Add note (proposed) | double-click on empty space: 250 ms, velocity = median of the song, hand by the rules' register split (right above G4 / left below) |
| Undo / Redo | `Ctrl+Z` / `Ctrl+Y` (also `Ctrl+Shift+Z`) and buttons |
| Play | `Space` / button: plays the current (edited) notes from the playhead, the notes fall like the preview; click a key on the keyboard to hear it |

Rules:
- Time precision 10 ms, minimum note length 20 ms; no grid (agreed).
- Notes never go below 0 s or outside A0..C8.
- Undo = snapshots of the note list taken before each action, up to 200 steps.
  Why snapshots and not "inverse commands": a song has at most ~10 000 notes, a copy is cheap,
  and snapshots cannot get out of step with the edit code. A drag is one step, not one per mouse
  move.
- Unsaved changes: a dot in the title and a "leave page?" warning.

### 6. Playback of the edited notes
`html-midi-player` (already loaded from the CDN) accepts a NoteSequence directly
(`player.noteSequence = ...`), so the edited notes are played without saving first. Pedal events
are included so it sounds like the original.

### 7. Links from the main page
- Each finished job gets an "Edit" button → `/editor.html?job=<id>`.
- An "Upload MIDI" button next to the YouTube form.
- The job card lists its saved versions with a download link each, and "Edit" per version.

## API
| Method | Path | Does |
|---|---|---|
| `GET` | `/api/jobs/{id}/notes?version=<name>` | notes + pedal as JSON (no version = the original) |
| `GET` | `/api/jobs/{id}/versions` | list of versions (name, note count, saved time) |
| `POST` | `/api/jobs/{id}/versions` | body `{name, notes, overwrite?}` → writes `versions/<name>.mid`; 409 if the name exists (unless overwriting a version, see "Open questions") |
| `GET` | `/api/jobs/{id}/versions/{name}/midi?download=1` | the version's `.mid`; download name `<title> - <name>.mid` |
| `POST` | `/api/uploads` | raw `.mid` → new job, returns the job |

Validation in the POST: pitch 21..108, velocity 1..127, `0 <= start < end`, at most 50 000 notes,
hand `R` or `L`.

## Main parts and how they connect
```
index.html ── "Edit" / "Upload MIDI" ──> editor.html
                                            │
editor.js (view + input + undo + clipboard) │  JSON
keyboard.js (shared key layout + colours)   ├──────> backend/app.py  (notes, versions, uploads)
html-midi-player (playback)                 │            │
                                            │        backend/editing.py (new: JSON <-> Note, version
                                            │            names, upload import), uses hands.py
                                            │            read_midi / read_hand_tracks / separate /
                                            │            write_hands_midi
                                            │        backend/jobs.py  (Job.source, add_upload,
                                            │            versions_dir)
```

## Steps (in order)
1. **Design** (designer → `docs/design/midi-editor.md`): editor layout (toolbar, ruler, view,
   keyboard), colours of selected notes / selection box / resize handles, upload button and the
   version list on the main page, empty and error states. Must match the current page style.
2. **Backend** (engineer): `backend/editing.py`, `Job.source`, `JobManager.add_upload`,
   endpoints above, tests.
3. **Shared keyboard** (engineer): move layout + colours + keyboard drawing from `falling.js`
   into `keyboard.js`; the main page must look and behave exactly as before.
4. **Editor, basics**: load notes, draw, scroll/zoom, select, delete, resize, switch hand,
   Save as.
5. **Editor, the rest**: move, copy/cut/paste, add note, undo/redo, unsaved warning.
6. **Playback** in the editor + links, upload button and version list on the main page.
7. **Check**: ruff, pytest, `/health`, then the editor in the browser pane on an existing job and
   on an uploaded test file (`data/cli/test_arpeggio.mid`).

## Tests (pytest, no network / GPU)
- JSON → MIDI → JSON round trip keeps pitches, hands, velocities, times (within 1 ms) and pedal.
- Saving a version leaves `result.mid` byte-for-byte unchanged.
- Existing version name → 409; bad names (`../x`, empty, too long) → 400.
- Invalid notes (pitch 200, end before start) → 422.
- Upload: 2-track file keeps its hands (incl. swapped track names); 1-track file is split by the
  rules; not-a-MIDI → 400; too large → 413; the uploaded bytes are kept as `original_upload.mid`.
- Upload jobs are not retranscribable and are listed with the other jobs.

## Risks
- **Mouse precision**: short notes (50 ms) are only a few pixels tall when zoomed out; resize
  handles get a minimum grab area, and zoom fixes the rest.
- **Performance**: 10 000 notes redrawn on every mouse move could lag. Only notes in the visible
  time window are drawn (notes are sorted by start; binary search, like the preview).
- **Refactor of `falling.js`**: touching the working preview could break it. Kept to moving
  functions without changing behaviour, and checked in the browser before the editor is built.
- **Tempo of uploads is lost** (fixed 120 bpm on save). Sound and timing are the same; only DAW
  bars would differ.
- **Cannot be verified by agents**: whether an edited song sounds right, by ear.

## Decisions (plan approved 2026-12-20)
The user approved the plan without answering the open questions, so the recommendations hold
(easy to change later):
1. **Add note by double-click**: in.
2. **"Save" for versions**: in. Overwrites the open version after a confirm; disabled while the
   original is open, so the original can never be overwritten.
3. **Deleting versions**: out for now.

### Design decisions (design approved 2026-12-20)
Answers to "Open decisions" at the end of `docs/design/midi-editor.md`:
1. Full 88-key keyboard in the editor: yes.
2. Both save buttons disabled when the song has 0 notes: yes.
3. `GET /api/jobs` (and `GET /api/jobs/{id}`) include each job's `versions`: yes.
4. Uploaded jobs: also write the 1-track (`single`) variant; there is no `sound` ("asli")
   variant, hide that item.
5. `Ctrl+S` / `Ctrl+Shift+S` and the "Edit" button in the preview area: yes.
6. No version picker inside the editor (versions open from the main page): ok for now.

## Design needed?
Yes: a new screen (the editor) plus new controls on the main page (Upload MIDI, Edit, version
list). The designer writes `docs/design/midi-editor.md`, matching `frontend/style.css` and the
existing Synthesia view.

## Relevant files
- `frontend/falling.js`: the Synthesia view to reuse (key layout, colours, keyboard drawing).
- `frontend/index.html`, `frontend/app.js`, `frontend/style.css`: main page, job cards, style.
- `backend/hands.py`: `read_midi`, `read_hand_tracks`, `separate`, `write_hands_midi`, `RIGHT`/`LEFT`.
- `backend/jobs.py`: `Job`, `JobManager` (`job_dir`, `midi_path`, `submit`, persistence).
- `backend/app.py`: API routes, `job_view`, static mount.
- `tests/test_backend.py`, `tests/test_hands.py`: test patterns and fakes.

## Progress
- [x] 1. [designer] design spec
- [x] 2. [engineer] backend + tests
- [x] 3. [engineer] shared `keyboard.js`
- [x] 4. [engineer] editor basics
- [x] 5. [engineer] editor rest
- [x] 6. [engineer] playback, main-page links, upload, version list
- [x] 7. [manager] verify: ruff, pytest, `/health`, editor in the browser pane
