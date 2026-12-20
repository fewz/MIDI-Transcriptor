"""Sound durations -> key-press durations.

The transcription model writes how long each note *sounds*. With the sustain pedal down
that is until the pedal comes up, so the piano roll shows long bars where the key was only
tapped. Here every pedal-extended note is cut to an estimate of when the key went up; the
pedal itself (CC64) stays in the file, so a player that applies it sounds the same.

Two sources, in order:
1. the video, when it shows the note (how long its key stays lit, see video_hands.py);
2. otherwise a rule: the real release under the pedal makes no sound, so it is an estimate
   (see docs/plans/key-press-durations.md). Tune the constants below by ear.
"""

from __future__ import annotations

import bisect
from dataclasses import replace
from pathlib import Path

from .hands import ControlChange, Note

SUSTAIN = 64
PEDAL_RELEASE_TOLERANCE_S = 0.15  # a note ending this soon after a pedal-up was held by it
NEXT_ONSET_MIN_GAP_S = 0.05  # a later note must start this much later to end this one
VOICE_RANGE = 12  # semitones: a later note this close in pitch is the same voice
MIN_DURATION_S = 0.10

VIDEO_MIN_CONFIDENCE = 0.5  # video durations below this use the rule instead
VIDEO_MIN_DURATION_S = 0.05
VIDEO_MAX_OVER_SOUND_S = 0.1  # a key cannot be held much longer than its note sounds


def sound_path_for(midi_path: Path) -> Path:
    """result.mid -> result_sound.mid (the untouched model output)."""
    return midi_path.with_name(f"{midi_path.stem}_sound{midi_path.suffix}")


def pedal_intervals(ccs: list[ControlChange]) -> list[tuple[float, float]]:
    """(down, up) times of the sustain pedal; a pedal never released ends at infinity."""
    out: list[tuple[float, float]] = []
    down: float | None = None
    for c in sorted((c for c in ccs if c.control == SUSTAIN), key=lambda c: c.time):
        if c.value >= 64 and down is None:
            down = c.time
        elif c.value < 64 and down is not None:
            out.append((down, c.time))
            down = None
    if down is not None:
        out.append((down, float("inf")))
    return out


def _pedal_extended(offset: float, pedals: list[tuple[float, float]], downs: list[float]) -> bool:
    i = bisect.bisect_right(downs, offset) - 1  # last pedal pressed before the offset
    if i < 0:
        return False
    _down, up = pedals[i]
    return offset <= up + PEDAL_RELEASE_TOLERANCE_S


def to_key_press(
    notes: list[Note],
    ccs: list[ControlChange],
    video: dict[int, tuple[float, float]] | None = None,
) -> list[Note]:
    """Key-press durations, in the order of `notes`.

    `video`: note index -> (duration, confidence) read from the video. A confident one is
    used, clamped to [VIDEO_MIN_DURATION_S, sound duration + VIDEO_MAX_OVER_SOUND_S] and cut
    before the next strike of the same key.
    Every other pedal-extended note is cut at the next onset of the same pitch or of the
    same voice (a later note within VOICE_RANGE semitones), whichever comes first: never
    longer than before, never shorter than MIN_DURATION_S (or its own length if shorter)."""
    video = video or {}
    pedals = pedal_intervals(ccs)
    downs = [d for d, _ in pedals]
    idx = sorted(range(len(notes)), key=lambda j: (notes[j].onset, notes[j].pitch))
    order = [notes[j] for j in idx]
    onsets = [n.onset for n in order]
    result: dict[int, Note] = {}
    for pos, n in enumerate(order):
        j = idx[pos]
        v = video.get(j)
        if v is not None and v[1] >= VIDEO_MIN_CONFIDENCE:
            end = n.onset + min(max(v[0], VIDEO_MIN_DURATION_S), n.offset - n.onset + VIDEO_MAX_OVER_SOUND_S)
            for m in order[pos + 1 :]:
                if m.onset >= end:
                    break
                if m.pitch == n.pitch and m.onset > n.onset:
                    end = max(m.onset - 0.005, n.onset + 0.01)
                    break
            result[j] = replace(n, offset=end)
            continue
        if not pedals or not _pedal_extended(n.offset, pedals, downs):
            result[j] = n
            continue
        end = n.offset
        k0 = k = bisect.bisect_left(onsets, n.onset + NEXT_ONSET_MIN_GAP_S)
        while k < len(order) and order[k].onset < end:
            m = order[k]
            if abs(m.pitch - n.pitch) <= VOICE_RANGE:
                end = m.onset
                break
            k += 1
        # the same key struck again sooner than the gap above (fast repeats)
        for m in order[bisect.bisect_right(onsets, n.onset):k0]:
            if m.pitch == n.pitch and m.onset < end:
                end = m.onset
                break
        end = max(end, n.onset + min(MIN_DURATION_S, n.offset - n.onset))
        result[j] = replace(n, offset=end)
    return [result[j] for j in range(len(notes))]


def write_midi(notes: list[Note], ccs: list[ControlChange], path: Path) -> None:
    """Single-track MIDI (channel 0) with the notes and control changes, 120 bpm."""
    import mido

    tpb, tempo = 480, 500_000
    ticks_per_s = tpb * 1_000_000 / tempo
    events: list[tuple[int, int, mido.Message]] = []  # (tick, order, msg); offs before ons
    for n in notes:
        on, off = round(n.onset * ticks_per_s), round(n.offset * ticks_per_s)
        events.append((on, 2, mido.Message("note_on", note=n.pitch, velocity=n.velocity)))
        events.append((max(off, on + 1), 0, mido.Message("note_off", note=n.pitch, velocity=0)))
    for c in ccs:
        events.append((round(c.time * ticks_per_s), 1, mido.Message("control_change", control=c.control, value=c.value)))
    events.sort(key=lambda e: (e[0], e[1]))
    tr = mido.MidiTrack()
    tr.append(mido.MetaMessage("set_tempo", tempo=tempo, time=0))
    tr.append(mido.Message("program_change", program=0, time=0))
    last = 0
    for tick, _, msg in events:
        tr.append(msg.copy(time=tick - last))
        last = tick
    tr.append(mido.MetaMessage("end_of_track", time=0))
    mid = mido.MidiFile(type=0, ticks_per_beat=tpb)
    mid.tracks.append(tr)
    mid.save(str(path))


def duration_stats(notes: list[Note]) -> dict:
    d = sorted(n.offset - n.onset for n in notes)
    if not d:
        return {"notes": 0}
    return {
        "notes": len(d),
        "median_s": round(d[len(d) // 2], 3),
        "p90_s": round(d[int(len(d) * 0.9)], 3),
        "over_1s_pct": round(100 * sum(x > 1 for x in d) / len(d), 1),
    }
