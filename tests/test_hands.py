import random
import time

from backend.hands import (
    LEFT,
    RIGHT,
    ControlChange,
    Hint,
    Note,
    accuracy,
    read_hand_tracks,
    read_midi,
    separate,
    write_hands_midi,
)


def song(parts):
    """parts: list of (onset, duration, pitch, hand) -> (notes, truth labels) sorted by onset."""
    rows = sorted(parts, key=lambda r: (r[0], r[2]))
    return [Note(o, o + d, p, 80) for o, d, p, _ in rows], [h for *_, h in rows]


def test_empty():
    assert separate([]) == []


def test_melody_over_bass():
    parts = []
    melody = [72, 74, 76, 77, 79, 77, 76, 74, 72, 71, 72, 76]
    for i, p in enumerate(melody):
        parts.append((i * 0.5, 0.45, p, RIGHT))
    for bar in range(3):  # broken-chord accompaniment, two notes per beat
        for j, p in enumerate([48, 55, 52, 55, 48, 55, 52, 55]):
            parts.append((bar * 2.0 + j * 0.25, 0.24, p, LEFT))
    notes, truth = song(parts)
    assert accuracy(separate(notes), truth) == 1.0


def test_melody_walks_down_into_middle_register():
    # The right hand plays a scale down to C4 while the left hand stays low:
    # continuity must keep the low melody notes in the right hand.
    parts = [(i * 0.3, 0.28, p, RIGHT) for i, p in enumerate([72, 71, 69, 67, 65, 64, 62, 60, 62, 64])]
    parts += [(i * 0.6, 0.55, p, LEFT) for i, p in enumerate([36, 43, 36, 43, 36])]
    notes, truth = song(parts)
    assert accuracy(separate(notes), truth) == 1.0


def test_seven_note_chord_needs_two_hands():
    pitches = [48, 52, 55, 60, 64, 67, 72]
    notes = [Note(0.0, 1.0, p, 80) for p in pitches]
    labels = separate(notes)
    assert labels.count(LEFT) >= 2 and labels.count(RIGHT) >= 2
    # no crossing: every left note is below every right note
    lows = [n.pitch for n, lab in zip(notes, labels) if lab == LEFT]
    highs = [n.pitch for n, lab in zip(notes, labels) if lab == RIGHT]
    assert max(lows) < min(highs)


def test_wide_interval_is_split():
    notes = [Note(0.0, 1.0, 40, 80), Note(0.0, 1.0, 76, 80)]
    assert separate(notes) == [LEFT, RIGHT]


def test_lone_low_note_goes_left_and_high_goes_right():
    assert separate([Note(0, 1, 33, 80)]) == [LEFT]
    assert separate([Note(0, 1, 84, 80)]) == [RIGHT]


def test_hints_win_over_rules():
    # A middle note the rules would give to the right hand, hinted as left.
    notes = [Note(0.0, 0.5, 64, 80), Note(0.0, 0.5, 79, 80)]
    labels = separate(notes, hints={0: Hint(LEFT, 1.0), 1: Hint(RIGHT, 1.0)})
    assert labels == [LEFT, RIGHT]
    labels = separate(notes, hints={0: Hint(RIGHT, 1.0), 1: Hint(RIGHT, 1.0)})
    assert labels == [RIGHT, RIGHT]


def test_midi_roundtrip(tmp_path):
    notes, truth = song([(0, 0.5, 72, RIGHT), (0, 1.0, 48, LEFT), (0.5, 0.5, 74, RIGHT), (1.0, 0.5, 50, LEFT)])
    ccs = [ControlChange(0.0, 64, 127), ControlChange(1.4, 64, 0)]
    path = tmp_path / "hands.mid"
    write_hands_midi(notes, truth, ccs, path)

    got_notes, got_labels = read_hand_tracks(path)
    assert got_labels == truth
    assert [(round(n.onset, 3), n.pitch) for n in got_notes] == [(round(n.onset, 3), n.pitch) for n in notes]

    merged, got_ccs = read_midi(path)
    assert len(merged) == 4
    assert {(c.control, c.value) for c in got_ccs} == {(64, 127), (64, 0)}


def test_speed_on_a_long_song():
    rnd = random.Random(1)
    notes = []
    t = 0.0
    for _ in range(1200):  # ~ a dense 4-minute piece
        t += rnd.choice([0.1, 0.2, 0.25])
        notes.append(Note(t, t + 0.3, rnd.randint(64, 88), 80))
        if rnd.random() < 0.6:
            notes.append(Note(t, t + 0.5, rnd.randint(36, 55), 80))
    start = time.perf_counter()
    labels = separate(notes)
    assert len(labels) == len(notes)
    assert time.perf_counter() - start < 20
