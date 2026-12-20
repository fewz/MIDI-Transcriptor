"""Split piano notes into right and left hand.

Two sources of information, combined in one cost function:
- hints: per-note hand labels read from the video colours (see video_hands.py), optional;
- physical rules: max 5 keys per hand, hand span, right hand above left, continuity,
  register. These decide every note without a hint.

The best assignment over the whole song is found with a beam search over "chords"
(notes that start together). For each chord the candidates are its pitch splits:
lowest k notes to the left hand, the rest to the right.
"""

from __future__ import annotations

import heapq
import math
from dataclasses import dataclass
from pathlib import Path

RIGHT, LEFT = "R", "L"

CHORD_WINDOW_S = 0.035  # notes starting this close together form one chord
RELEASE_TOLERANCE_S = 0.06  # legato overlap: a note ending this soon counts as released
BEAM_WIDTH = 48


@dataclass(frozen=True)
class Weights:
    fingers: float = 40.0  # per key above 5 held by one hand
    span_soft: float = 2.0  # per semitone above SPAN_SOFT
    span_hard: float = 25.0  # per semitone above SPAN_HARD
    cross: float = 6.0  # per semitone the left hand is above the right hand
    move: float = 0.35  # per semitone a hand moves (less after a pause)
    register: float = 0.12  # per semitone a hand plays in the other hand's register
    hint: float = 60.0  # going against a video colour hint (scaled by its confidence)


SPAN_SOFT = 12
SPAN_HARD = 16
RIGHT_LOW = 55  # the right hand is rarely below G3 ...
LEFT_HIGH = 67  # ... and the left hand rarely above G4


@dataclass(frozen=True)
class Note:
    onset: float
    offset: float
    pitch: int
    velocity: int


@dataclass(frozen=True)
class ControlChange:
    time: float
    control: int
    value: int


# ---- MIDI in / out ----------------------------------------------------------


def _events_in_seconds(mid, tracks) -> list[tuple[float, object]]:
    """Messages of the given tracks merged, with absolute time in seconds
    (tempo changes are taken from the same merged stream)."""
    import mido

    out, t, tempo = [], 0.0, 500_000
    for msg in mido.merge_tracks(tracks):
        if msg.time:
            t += mido.tick2second(msg.time, mid.ticks_per_beat, tempo)
        if msg.type == "set_tempo":
            tempo = msg.tempo
        out.append((t, msg))
    return out


def _parse(events) -> tuple[list[Note], list[ControlChange]]:
    notes: list[Note] = []
    ccs: list[ControlChange] = []
    open_notes: dict[tuple[int, int], list[tuple[float, int]]] = {}
    t = 0.0
    for t, msg in events:
        if msg.type == "note_on" and msg.velocity > 0:
            open_notes.setdefault((msg.channel, msg.note), []).append((t, msg.velocity))
        elif msg.type in ("note_off", "note_on"):
            stack = open_notes.get((msg.channel, msg.note))
            if stack:
                onset, vel = stack.pop(0)
                notes.append(Note(onset, max(t, onset + 0.01), msg.note, vel))
        elif msg.type == "control_change":
            ccs.append(ControlChange(t, msg.control, msg.value))
    for (_, pitch), stack in open_notes.items():  # never released: end them at the last event
        for onset, vel in stack:
            notes.append(Note(onset, max(t, onset + 0.01), pitch, vel))
    notes.sort(key=lambda n: (n.onset, n.pitch))
    return notes, ccs


def read_midi(path: Path) -> tuple[list[Note], list[ControlChange]]:
    """All notes and control changes of a MIDI file (all tracks merged), in seconds."""
    import mido

    mid = mido.MidiFile(str(path))
    return _parse(_events_in_seconds(mid, mid.tracks))


def read_hand_tracks(path: Path) -> tuple[list[Note], list[str]]:
    """Ground truth from a MIDI whose hands are separate tracks. The first two tracks with
    notes are right and left, unless their names say otherwise (left / lh / kiri ...)."""
    import mido

    mid = mido.MidiFile(str(path))
    tempo_map = [m for m in mid.tracks[0] if m.is_meta] if mid.tracks else []
    with_notes = []
    for tr in mid.tracks:
        notes, _ = _parse(_events_in_seconds(mid, [mido.MidiTrack(tempo_map), tr]))
        if notes:
            with_notes.append((tr.name.lower(), notes))
    if len(with_notes) < 2:
        raise ValueError("MIDI ini tidak punya dua track dengan not (kanan dan kiri).")
    (n1, a), (n2, b) = with_notes[:2]
    if any(k in n1 for k in ("left", "l.h", "lh", "kiri")) or any(
        k in n2 for k in ("right", "r.h", "rh", "kanan")
    ):
        a, b = b, a
    pairs = sorted([(n, RIGHT) for n in a] + [(n, LEFT) for n in b], key=lambda x: (x[0].onset, x[0].pitch))
    return [n for n, _ in pairs], [lab for _, lab in pairs]


def write_hands_midi(
    notes: list[Note], labels: list[str], ccs: list[ControlChange], path: Path
) -> None:
    """Type-1 MIDI: track 1 'Right Hand' (channel 0), track 2 'Left Hand' (channel 1).
    Control changes (sustain pedal) are copied to both, so each track alone sounds right."""
    import mido

    tpb, tempo = 480, 500_000  # 120 bpm -> 960 ticks per second
    ticks_per_s = tpb * 1_000_000 / tempo

    def track(name: str, channel: int, hand: str) -> mido.MidiTrack:
        events: list[tuple[int, int, mido.Message]] = []  # (tick, order, msg); offs before ons
        for n, lab in zip(notes, labels, strict=True):
            if lab != hand:
                continue
            on, off = round(n.onset * ticks_per_s), round(n.offset * ticks_per_s)
            events.append((on, 1, mido.Message("note_on", note=n.pitch, velocity=n.velocity, channel=channel)))
            events.append((max(off, on + 1), 0, mido.Message("note_off", note=n.pitch, velocity=0, channel=channel)))
        for c in ccs:
            msg = mido.Message("control_change", control=c.control, value=c.value, channel=channel)
            events.append((round(c.time * ticks_per_s), 0, msg))
        events.sort(key=lambda e: (e[0], e[1]))
        tr = mido.MidiTrack()
        tr.append(mido.MetaMessage("track_name", name=name, time=0))
        tr.append(mido.Message("program_change", program=0, channel=channel, time=0))
        last = 0
        for tick, _, msg in events:
            tr.append(msg.copy(time=tick - last))
            last = tick
        tr.append(mido.MetaMessage("end_of_track", time=0))
        return tr

    mid = mido.MidiFile(type=1, ticks_per_beat=tpb)
    meta = mido.MidiTrack()
    meta.append(mido.MetaMessage("set_tempo", tempo=tempo, time=0))
    meta.append(mido.MetaMessage("time_signature", numerator=4, denominator=4, time=0))
    meta.append(mido.MetaMessage("end_of_track", time=0))
    mid.tracks += [meta, track("Right Hand", 0, RIGHT), track("Left Hand", 1, LEFT)]
    mid.save(str(path))


# ---- separation -------------------------------------------------------------


@dataclass(frozen=True)
class Hint:
    hand: str  # RIGHT or LEFT
    confidence: float  # 0..1


@dataclass
class _Hand:
    held: tuple[tuple[float, int], ...] = ()  # (offset, pitch) of keys still down
    pos: float | None = None  # where the hand is (mean pitch of what it last played)
    last_t: float = -1e9


@dataclass
class _State:
    cost: float
    right: _Hand
    left: _Hand
    split: int  # how many of this chord's notes (lowest first) went left
    parent: _State | None

    def __lt__(self, other: _State) -> bool:
        return self.cost < other.cost


def group_chords(notes: list[Note]) -> list[list[int]]:
    """Indices of notes, grouped by (nearly) simultaneous onset, each group sorted by pitch."""
    order = sorted(range(len(notes)), key=lambda i: (notes[i].onset, notes[i].pitch))
    groups: list[list[int]] = []
    start = -1e9
    for i in order:
        if groups and notes[i].onset - start <= CHORD_WINDOW_S:
            groups[-1].append(i)
        else:
            groups.append([i])
            start = notes[i].onset
    for g in groups:
        g.sort(key=lambda i: notes[i].pitch)
    return groups


def _hand_cost(
    hand: _Hand, new: list[int], t: float, w: Weights, is_right: bool
) -> tuple[float, _Hand]:
    held = tuple(h for h in hand.held if h[0] > t + RELEASE_TOLERANCE_S)
    if not new:
        return 0.0, _Hand(held, hand.pos, hand.last_t)
    pitches = [p for _, p in held] + new
    cost = 0.0
    if len(pitches) > 5:
        cost += w.fingers * (len(pitches) - 5)
    span = max(pitches) - min(pitches)
    if span > SPAN_SOFT:
        cost += w.span_soft * (span - SPAN_SOFT)
    if span > SPAN_HARD:
        cost += w.span_hard * (span - SPAN_HARD)
    center = sum(new) / len(new)
    if hand.pos is not None:
        pause = max(0.0, t - hand.last_t)
        cost += w.move * abs(center - hand.pos) / (1.0 + pause)
    if is_right:
        cost += w.register * sum(max(0, RIGHT_LOW - p) for p in new)
    else:
        cost += w.register * sum(max(0, p - LEFT_HIGH) for p in new)
    return cost, _Hand(held, center, t)


def separate(
    notes: list[Note],
    hints: dict[int, Hint] | None = None,
    weights: Weights | None = None,
    beam_width: int = BEAM_WIDTH,
) -> list[str]:
    """Hand label (RIGHT / LEFT) for every note, in the order of `notes`."""
    if not notes:
        return []
    w = weights or Weights()
    hints = hints or {}
    groups = group_chords(notes)
    beam: list[_State] = [_State(0.0, _Hand(), _Hand(), 0, None)]

    for g in groups:
        t = notes[g[0]].onset
        pitches = [notes[i].pitch for i in g]
        hint_cost_left = [0.0] * len(g)  # cost if note j goes left
        hint_cost_right = [0.0] * len(g)
        for j, i in enumerate(g):
            h = hints.get(i)
            if h is not None:
                if h.hand == RIGHT:
                    hint_cost_left[j] = w.hint * h.confidence
                else:
                    hint_cost_right[j] = w.hint * h.confidence
        # prefix sums: cost of hints when the lowest k notes go left
        hint_split = []
        for k in range(len(g) + 1):
            hint_split.append(sum(hint_cost_left[:k]) + sum(hint_cost_right[k:]))

        candidates: list[_State] = []
        for st in beam:
            for k in range(len(g) + 1):
                left_new, right_new = pitches[:k], pitches[k:]
                cl, left = _hand_cost(st.left, left_new, t, w, is_right=False)
                cr, right = _hand_cost(st.right, right_new, t, w, is_right=True)
                cost = st.cost + cl + cr + hint_split[k]
                # crossing: any key of the left hand above any key of the right hand
                lp = [p for _, p in left.held] + left_new
                rp = [p for _, p in right.held] + right_new
                if lp and rp and max(lp) >= min(rp):
                    cost += w.cross * (max(lp) - min(rp) + 1)
                # keys now down, for the 5-finger and span checks of later chords
                left = _Hand(left.held + tuple((notes[i].offset, notes[i].pitch) for i in g[:k]), left.pos, left.last_t)
                right = _Hand(right.held + tuple((notes[i].offset, notes[i].pitch) for i in g[k:]), right.pos, right.last_t)
                candidates.append(_State(cost, right, left, k, st))

        # keep the best states, one per (rounded) hand-position pair so the beam stays diverse
        best: dict[tuple, _State] = {}
        for c in heapq.nsmallest(beam_width * 4, candidates):
            key = (
                None if c.left.pos is None else round(c.left.pos),
                None if c.right.pos is None else round(c.right.pos),
                len(c.left.held),
                len(c.right.held),
            )
            if key not in best:
                best[key] = c
            if len(best) >= beam_width:
                break
        beam = list(best.values())

    # walk back from the best final state
    st: _State | None = min(beam)
    labels = [RIGHT] * len(notes)
    for g in reversed(groups):
        assert st is not None
        for j, i in enumerate(g):
            labels[i] = LEFT if j < st.split else RIGHT
        st = st.parent
    return labels


def accuracy(predicted: list[str], truth: list[str]) -> float:
    if not truth:
        return math.nan
    return sum(p == t for p, t in zip(predicted, truth, strict=True)) / len(truth)
