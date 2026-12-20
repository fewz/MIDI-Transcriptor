import pytest

from backend.hands import LEFT, RIGHT, accuracy, separate
from backend.video_hands import (
    COLORS,
    NO_COLORS,
    NO_KEYBOARD,
    NO_MATCH,
    analyse,
    detect_keyboard,
    median_frame,
)
from tests.video_fixtures import GREEN, example_song, make_video, noise_video


@pytest.fixture(scope="module")
def song():
    return example_song()


def test_keyboard_found_with_note_names(tmp_path, song):
    notes, hands = song
    path = tmp_path / "v.mp4"
    make_video(path, notes, hands)
    kb = detect_keyboard(median_frame(path))
    assert kb is not None
    assert kb.last_white - kb.first_white + 1 == 52  # 88-key piano
    # relative index 0 is a C: the lowest visible white key of an 88-key piano is A
    assert kb.first_white % 7 == 5


def test_hands_from_colours(tmp_path, song):
    notes, hands = song
    path = tmp_path / "v.mp4"
    make_video(path, notes, hands)
    res = analyse(path, notes)
    assert res.status == COLORS, res.details
    hinted = [(res.hints[i].hand, hands[i]) for i in res.hints]
    assert len(hinted) >= 0.9 * len(notes)
    assert sum(a == b for a, b in hinted) / len(hinted) >= 0.98
    assert accuracy(separate(notes, res.hints), hands) >= 0.98


def test_cropped_keyboard_and_video_offset(tmp_path, song):
    notes, hands = song
    path = tmp_path / "v.mp4"
    make_video(path, notes, hands, low=36, high=96, video_lead_s=0.2)  # 61 keys, C2..C7
    res = analyse(path, notes)
    assert res.status == COLORS, res.details
    assert abs(res.details["offset_s"] - 0.2) <= 0.1  # within 3 frames
    assert accuracy(separate(notes, res.hints), hands) >= 0.98


def test_trimmed_audio_start(tmp_path, song):
    # The audio was trimmed to start at 1.0 s of the video: note times are relative to that.
    notes, hands = song
    path = tmp_path / "v.mp4"
    make_video(path, notes, hands, video_lead_s=1.0)
    res = analyse(path, notes, start_s=1.0)
    assert res.status == COLORS, res.details
    assert abs(res.details["offset_s"]) <= 0.1


def test_one_colour_means_no_hints(tmp_path, song):
    notes, hands = song
    path = tmp_path / "v.mp4"
    make_video(path, notes, hands, colours={RIGHT: GREEN, LEFT: GREEN})
    res = analyse(path, notes)
    assert res.status == NO_COLORS, res.details
    assert res.hints == {}


def test_no_keyboard(tmp_path, song):
    notes, _ = song
    path = tmp_path / "v.mp4"
    noise_video(path)
    res = analyse(path, notes)
    assert res.status in (NO_KEYBOARD, NO_MATCH), res.details  # either way: rules decide
    assert res.hints == {}


def test_without_falling_notes(tmp_path, song):
    # Only the keys light up (no falling bars): still enough.
    notes, hands = song
    path = tmp_path / "v.mp4"
    make_video(path, notes, hands, falling=False)
    res = analyse(path, notes)
    assert res.status == COLORS, res.details
    assert accuracy(separate(notes, res.hints), hands) >= 0.98


# ---- key-press durations ------------------------------------------------------------

FRAME = 1 / 30


def as_sound(notes, extra=1.5):
    """What the audio model gives under the pedal: every note rings `extra` s longer."""
    from backend.hands import Note

    return [Note(n.onset, n.offset + extra, n.pitch, n.velocity) for n in notes]


def check_durations(res, true_notes, min_found=0.9, tol=2 * FRAME):
    found = res.durations
    assert len(found) >= min_found * len(true_notes), res.details
    good = [j for j, (d, _) in found.items() if abs(d - (true_notes[j].offset - true_notes[j].onset)) <= tol]
    assert len(good) >= 0.95 * len(found), [
        (j, round(found[j][0], 3), round(true_notes[j].offset - true_notes[j].onset, 3))
        for j in found if j not in good][:10]


@pytest.mark.parametrize(("falling", "light_keys", "source"), [
    (True, True, None),  # both: whichever wins the sync
    (False, True, "keys"),  # lit keys only
    (True, False, "falling"),  # falling bars only
])
def test_durations_from_video_not_from_pedal(tmp_path, song, falling, light_keys, source):
    notes, hands = song
    path = tmp_path / "v.mp4"
    make_video(path, notes, hands, falling=falling, light_keys=light_keys, video_lead_s=0.1)
    res = analyse(path, as_sound(notes))
    if source:
        assert res.details["source"] == source, res.details
    check_durations(res, notes)


def test_durations_without_hand_colours(tmp_path, song):
    notes, hands = song
    path = tmp_path / "v.mp4"
    make_video(path, notes, hands, colours={RIGHT: GREEN, LEFT: GREEN})
    res = analyse(path, as_sound(notes))
    assert res.status == NO_COLORS
    check_durations(res, notes)


def test_repeated_key_drawn_as_one_bar_is_cut_at_next_strike(tmp_path, song):
    from backend.hands import Note

    notes, hands = song
    pair = [Note(8.0, 8.5, 70, 80), Note(8.5, 9.0, 70, 80)]  # one solid bar 8.0..9.0
    notes, hands = notes + pair, hands + [RIGHT, RIGHT]
    path = tmp_path / "v.mp4"
    make_video(path, notes, hands)
    res = analyse(path, as_sound(notes))
    first, second = len(notes) - 2, len(notes) - 1
    d1, c1 = res.durations[first]
    d2, _ = res.durations[second]
    assert abs(d1 - 0.5) <= 2 * FRAME and c1 < 1.0  # merged: cut, lower confidence
    assert abs(d2 - 0.5) <= 2 * FRAME


def test_note_off_the_keyboard_has_no_duration(tmp_path, song):
    from backend.hands import Note

    notes, hands = song
    notes, hands = notes + [Note(3.0, 3.5, 100, 80)], hands + [RIGHT]  # above C7
    path = tmp_path / "v.mp4"
    make_video(path, notes, hands, low=36, high=96)
    res = analyse(path, as_sound(notes))
    assert len(notes) - 1 not in res.durations
    check_durations(res, notes, min_found=0.85)


def test_no_durations_without_keyboard(tmp_path, song):
    notes, _ = song
    path = tmp_path / "v.mp4"
    noise_video(path)
    assert analyse(path, notes).durations == {}
