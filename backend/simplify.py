"""Simplify thick chords: per hand, a chord with many notes keeps only a few.

The lowest (bass) and highest (melody) note of a chord always stay; with keep >= 3 the
rest are inner notes evenly spaced between them. See docs/plans/simplify-chords.md.
"""

from __future__ import annotations

from .hands import Note, group_chords

DEFAULT_MIN_NOTES = 5
DEFAULT_KEEP = 3


def pick(n: int, keep: int) -> list[int]:
    """Positions (0 = lowest) of the notes to keep out of a chord of n notes."""
    if n <= keep:
        return list(range(n))
    if keep == 1:
        return [n - 1]
    return sorted({round(i * (n - 1) / (keep - 1)) for i in range(keep)})


def simplify(
    notes: list[Note],
    labels: list[str],
    min_notes: int = DEFAULT_MIN_NOTES,
    keep: int = DEFAULT_KEEP,
) -> list[int]:
    """Indices (into notes, ascending) of the notes that stay. Chords of one hand with at
    least min_notes notes are cut down to keep notes; every other note stays."""
    if keep < 1 or min_notes <= keep:
        raise ValueError("keep harus minimal 1 dan lebih kecil dari min_notes.")
    removed: set[int] = set()
    for hand in sorted(set(labels)):
        idx = [i for i, h in enumerate(labels) if h == hand]
        for group in group_chords([notes[i] for i in idx]):
            # a pitch played twice in one chord counts once
            by_pitch: dict[int, list[int]] = {}
            for g in group:
                by_pitch.setdefault(notes[idx[g]].pitch, []).append(idx[g])
            if len(by_pitch) < min_notes:
                continue
            pitches = sorted(by_pitch)
            kept = {pitches[p] for p in pick(len(pitches), keep)}
            for p, ids in by_pitch.items():
                removed.update(ids if p not in kept else ids[1:])
    return [i for i in range(len(notes)) if i not in removed]
