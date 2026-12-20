import pytest

from backend.hands import ControlChange, Note
from backend.keypress import (
    MIN_DURATION_S,
    pedal_intervals,
    to_key_press,
)


def pedal(down: float, up: float) -> list[ControlChange]:
    return [ControlChange(down, 64, 127), ControlChange(up, 64, 0)]


def ends(notes):
    return [round(n.offset, 3) for n in sorted(notes, key=lambda n: (n.onset, n.pitch))]


def test_without_pedal_nothing_changes():
    notes = [Note(0.0, 2.0, 60, 80), Note(0.5, 2.0, 62, 80)]
    assert to_key_press(notes, []) == notes


def test_note_ending_outside_pedal_is_kept():
    # pedal 5..6 s; this note ends at 2 s, long before: the model's offset is the key-up
    notes = [Note(0.0, 2.0, 60, 80), Note(0.5, 2.0, 62, 80)]
    assert ends(to_key_press(notes, pedal(5.0, 6.0))) == [2.0, 2.0]


def test_melody_under_pedal_becomes_legato():
    # E5 D5 C5, all ringing until the pedal-up at 3.0
    notes = [Note(0.0, 3.0, 76, 80), Note(0.5, 3.0, 74, 80), Note(1.0, 3.0, 72, 80)]
    assert ends(to_key_press(notes, pedal(0.0, 3.0))) == [0.5, 1.0, 3.0]


def test_note_ending_just_after_pedal_up_counts_as_pedal_held():
    notes = [Note(0.0, 3.1, 76, 80), Note(0.5, 3.1, 74, 80)]
    assert ends(to_key_press(notes, pedal(0.0, 3.0))) == [0.5, 3.1]


def test_far_voice_does_not_cut():
    # bass C2 held, melody two octaves up: the melody does not end the bass
    notes = [Note(0.0, 3.0, 36, 80), Note(0.5, 3.0, 72, 80), Note(1.0, 3.0, 74, 80)]
    assert ends(to_key_press(notes, pedal(0.0, 3.0))) == [3.0, 1.0, 3.0]


def test_chord_notes_do_not_cut_each_other():
    # C-E-G struck together (within the 50 ms gap), then F 1 s later
    notes = [Note(0.0, 3.0, 60, 80), Note(0.01, 3.0, 64, 80), Note(0.02, 3.0, 67, 80), Note(1.0, 3.0, 65, 80)]
    assert ends(to_key_press(notes, pedal(0.0, 3.0))) == [1.0, 1.0, 1.0, 3.0]


def test_same_key_repeated_fast_is_cut_before_restrike():
    notes = [Note(0.0, 3.0, 60, 80), Note(0.03, 3.0, 60, 80)]
    out = to_key_press(notes, pedal(0.0, 3.0))
    assert ends(out)[0] == pytest.approx(MIN_DURATION_S)  # cut at 0.03, raised to the minimum


def test_minimum_duration_and_never_longer():
    notes = [Note(0.0, 3.0, 60, 80), Note(0.06, 3.0, 62, 80), Note(1.0, 1.05, 90, 80)]
    out = sorted(to_key_press(notes, pedal(0.0, 3.0)), key=lambda n: n.onset)
    assert out[0].offset == pytest.approx(MIN_DURATION_S)
    assert out[2].offset == pytest.approx(1.05)  # already short, not lengthened


def test_pedal_never_released():
    assert pedal_intervals([ControlChange(1.0, 64, 127)]) == [(1.0, float("inf"))]


# ---- video durations first ------------------------------------------------------


def test_video_duration_wins_over_rule():
    # E5 D5 C5 under the pedal; the video says E5 was held only 0.2 s
    notes = [Note(0.0, 3.0, 76, 80), Note(0.5, 3.0, 74, 80), Note(1.0, 3.0, 72, 80)]
    out = to_key_press(notes, pedal(0.0, 3.0), video={0: (0.2, 1.0)})
    assert ends(out) == [0.2, 1.0, 3.0]  # note 0 from the video, the others from the rule


def test_low_confidence_video_duration_uses_rule():
    notes = [Note(0.0, 3.0, 76, 80), Note(0.5, 3.0, 74, 80)]
    out = to_key_press(notes, pedal(0.0, 3.0), video={0: (0.2, 0.3)})
    assert ends(out) == [0.5, 3.0]


def test_video_duration_clamped_to_sound_and_next_strike():
    notes = [Note(0.0, 1.0, 60, 80), Note(2.0, 2.4, 62, 80), Note(2.3, 2.6, 62, 80)]
    out = to_key_press(notes, [], video={0: (5.0, 1.0), 1: (1.0, 1.0)})
    assert out[0].offset == pytest.approx(1.1)  # sound 1.0 s + 0.1 s at most
    assert out[1].offset == pytest.approx(2.295)  # before the same key is struck again


def test_video_durations_without_pedal_and_order_kept():
    # input not sorted: the output keeps the input order (indices match the video's)
    notes = [Note(1.0, 2.0, 64, 80), Note(0.0, 2.0, 60, 80)]
    out = to_key_press(notes, [], video={0: (0.4, 1.0)})
    assert [n.pitch for n in out] == [64, 60]
    assert out[0].offset == pytest.approx(1.4)
    assert out[1].offset == pytest.approx(2.0)  # no pedal, no video: unchanged
