from pathlib import Path

import pytest

from backend.hands import LEFT, RIGHT, ControlChange, Note, read_hand_tracks, read_midi
from backend.keypress import sound_path_for, write_midi
from backend.pipeline import ensure_finished, find_video, finish_midi, single_path_for
from tests.video_fixtures import example_song, make_video, noise_video

PEDAL = [ControlChange(0.0, 64, 127), ControlChange(3.0, 64, 0)]


def ends(notes):
    return sorted(round(n.offset, 2) for n in notes)


def write_sound(path: Path) -> None:
    # melody E5 D5 + a bass C2, all ringing to the pedal-up at 3 s
    write_midi([Note(0.0, 3.0, 76, 80), Note(0.5, 3.0, 74, 80), Note(0.0, 3.0, 36, 80)], PEDAL, path)


def test_finish_without_video_writes_hands_and_single(tmp_path):
    sound, midi = tmp_path / "result_sound.mid", tmp_path / "result.mid"
    write_sound(sound)
    info = finish_midi(sound, midi)
    assert info["hand_source"] == "rules" and info["video_duration_notes"] == 0
    assert (info["right_count"], info["left_count"]) == (2, 1)
    notes, labels = read_hand_tracks(midi)  # two tracks: right, left
    assert sorted(n.pitch for n, h in zip(notes, labels, strict=True) if h == LEFT) == [36]
    single, ccs = read_midi(single_path_for(midi))
    assert ends(single) == [0.5, 3.0, 3.0]  # pedal rule: E5 cut at D5
    assert len(ccs) == 2  # pedal kept


def test_finish_with_video_uses_video_durations_and_colours(tmp_path):
    true, hands = example_song()
    sound_notes = [Note(n.onset, n.offset + 1.5, n.pitch, n.velocity) for n in true]
    sound, midi = tmp_path / "result_sound.mid", tmp_path / "result.mid"
    write_midi(sound_notes, [ControlChange(0.0, 64, 127), ControlChange(20.0, 64, 0)], sound)
    video = tmp_path / "video.mp4"
    make_video(video, true, hands)
    info = finish_midi(sound, midi, video)
    assert info["hand_source"] == "video", info
    assert info["video_duration_notes"] >= 0.9 * len(true)
    notes, labels = read_hand_tracks(midi)
    by_key = {(round(n.onset, 2), n.pitch): (n, lab) for n, lab in zip(notes, labels, strict=True)}
    right = 0
    for t, h in zip(true, hands, strict=True):
        n, lab = by_key[(round(t.onset, 2), t.pitch)]
        assert abs((n.offset - n.onset) - (t.offset - t.onset)) <= 0.07
        right += lab == h
    assert right / len(true) >= 0.95


def test_unreadable_video_falls_back_to_rules(tmp_path):
    sound, midi = tmp_path / "result_sound.mid", tmp_path / "result.mid"
    write_sound(sound)
    video = tmp_path / "video.mp4"
    video.write_bytes(b"not a video")
    info = finish_midi(sound, midi, video)
    assert info["hand_source"] == "rules" and info["video_status"] == "error"
    assert midi.exists() and single_path_for(midi).exists()


def test_video_without_keyboard_falls_back_to_rules(tmp_path):
    sound, midi = tmp_path / "result_sound.mid", tmp_path / "result.mid"
    write_sound(sound)
    noise_video(tmp_path / "video.mp4")
    info = finish_midi(sound, midi, find_video(tmp_path))
    assert info["hand_source"] == "rules" and info["video_duration_notes"] == 0


@pytest.mark.parametrize("had_sound_file", [False, True])
def test_old_jobs_are_brought_up_to_date_once(tmp_path, had_sound_file):
    midi = tmp_path / "result.mid"
    if had_sound_file:  # made by the key-press version: result.mid single track, no _single
        write_sound(sound_path_for(midi))
        write_midi([Note(0.0, 0.5, 76, 80)], PEDAL, midi)
    else:  # made before key-press durations: result.mid is the model output
        write_sound(midi)
    info = ensure_finished(midi)
    assert info is not None and info["hand_source"] == "rules"
    assert ends(read_midi(sound_path_for(midi))[0]) == [3.0, 3.0, 3.0]
    assert ends(read_midi(single_path_for(midi))[0]) == [0.5, 3.0, 3.0]
    assert ensure_finished(midi) is None  # second time: nothing to do


def test_old_job_conversion_failure_leaves_files(tmp_path):
    midi = tmp_path / "result.mid"
    midi.write_bytes(b"MThd broken")
    with pytest.raises(Exception):  # noqa: B017 - any parse error
        ensure_finished(midi)
    assert midi.read_bytes() == b"MThd broken"
    assert not sound_path_for(midi).exists()


def test_find_video_ignores_partial_downloads(tmp_path):
    (tmp_path / "video.mp4.part").write_bytes(b"x")
    assert find_video(tmp_path) is None
    (tmp_path / "video.webm").write_bytes(b"x")
    assert find_video(tmp_path) == tmp_path / "video.webm"


def test_right_hand_is_first_track(tmp_path):
    sound, midi = tmp_path / "result_sound.mid", tmp_path / "result.mid"
    write_sound(sound)
    finish_midi(sound, midi)
    _, labels = read_hand_tracks(midi)
    assert labels.count(RIGHT) == 2


def test_finish_drops_ghost_notes_from_every_file(tmp_path):
    sound, midi = tmp_path / "result_sound.mid", tmp_path / "result.mid"
    real = [Note(0.0, 3.0, 60, 80), Note(0.0, 3.0, 64, 80), Note(1.0, 1.06, 67, 70)]  # 60 ms staccato stays
    ghosts = [Note(0.0, 0.01, 72, 50), Note(2.0, 2.02, 48, 40)]  # 1-2 frames: an overtone, a blip
    write_midi(real + ghosts, PEDAL, sound)
    info = finish_midi(sound, midi)
    assert (info["note_count"], info["ghost_notes_removed"]) == (3, 2)
    for path in (sound, midi, single_path_for(midi)):
        notes, _ = read_midi(path)
        assert sorted(n.pitch for n in notes) == [60, 64, 67], path.name
    assert len(read_midi(sound)[1]) == 2  # pedal kept in the rewritten model output


def test_finish_leaves_sound_file_alone_without_ghosts(tmp_path):
    sound, midi = tmp_path / "result_sound.mid", tmp_path / "result.mid"
    write_sound(sound)
    before = sound.read_bytes()
    info = finish_midi(sound, midi)
    assert info["ghost_notes_removed"] == 0
    assert sound.read_bytes() == before
