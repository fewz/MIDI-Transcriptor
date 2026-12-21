"""Remove ghost notes from the model output.

The transcription model sometimes reports a note that lasts a single frame (10 ms): almost
always next to a real chord, often an octave above or below one of its notes (an overtone
mistaken for a key). Such a note makes no sound you can hear, but it shows up in the piano
roll as a sliver on the chord's line. A real piano note sounds much longer, even staccato,
so every note this short is dropped.
"""

from __future__ import annotations

from .hands import Note

GHOST_MAX_S = 0.03  # a note sounding shorter than this is a ghost (model frames are 10 ms)


def is_ghost(note: Note) -> bool:
    return note.offset - note.onset < GHOST_MAX_S


def drop_ghosts(notes: list[Note]) -> list[Note]:
    """The notes without the ghost notes, in the same order."""
    return [n for n in notes if not is_ghost(n)]
