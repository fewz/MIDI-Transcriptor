import pytest
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.hands import LEFT, RIGHT, Note
from backend.jobs import JobManager
from backend.simplify import pick, simplify


def chord(pitches, t=0.0, spread=0.0):
    return [Note(t + i * spread, t + 1.0, p, 80) for i, p in enumerate(pitches)]


def kept_pitches(notes, keep):
    return sorted(notes[i].pitch for i in keep)


def test_pick_keeps_outer_voices():
    assert pick(5, 2) == [0, 4]
    assert pick(5, 3) == [0, 2, 4]
    assert pick(6, 3) == [0, 2, 5]
    assert pick(3, 3) == [0, 1, 2]


def test_five_note_chord_keeps_bass_and_melody():
    notes = chord([60, 64, 67, 72, 76])
    labels = [RIGHT] * 5
    assert kept_pitches(notes, simplify(notes, labels, 5, 2)) == [60, 76]
    assert kept_pitches(notes, simplify(notes, labels, 5, 3)) == [60, 67, 76]


def test_small_chords_and_single_notes_stay():
    notes = chord([60, 64, 67, 72]) + chord([70], t=2.0)
    assert simplify(notes, [RIGHT] * 5, 5, 2) == list(range(5))


def test_each_hand_is_simplified_on_its_own():
    left = chord([36, 43, 48, 52, 55])
    right = chord([64, 67, 72, 76, 79])
    notes = left + right
    labels = [LEFT] * 5 + [RIGHT] * 5
    assert kept_pitches(notes, simplify(notes, labels, 5, 2)) == [36, 55, 64, 79]
    # two hands of 3 notes each: no hand reaches 5, nothing is removed
    notes = chord([36, 43, 48]) + chord([64, 67, 72])
    assert simplify(notes, [LEFT] * 3 + [RIGHT] * 3, 5, 2) == list(range(6))


def test_notes_starting_apart_are_separate_chords():
    notes = chord([60, 64, 67, 72, 76], spread=0.2)  # an arpeggio, not a chord
    assert simplify(notes, [RIGHT] * 5, 5, 2) == list(range(5))


def test_bad_numbers_are_refused():
    with pytest.raises(ValueError):
        simplify([], [], 3, 3)


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(JobManager(tmp_path, None, None))) as c:
        yield c


def as_json(notes, hand="R"):
    return [{"pitch": n.pitch, "start": n.onset, "end": n.offset, "velocity": n.velocity, "hand": hand} for n in notes]


def test_api_returns_indices_to_keep(client):
    body = {"notes": as_json(chord([60, 64, 67, 72, 76])), "min_notes": 5, "keep": 2}
    r = client.post("/api/simplify", json=body)
    assert r.status_code == 200
    assert r.json() == {"keep": [0, 4], "removed": 3}


def test_api_refuses_keep_not_below_min(client):
    body = {"notes": as_json(chord([60, 64])), "min_notes": 3, "keep": 3}
    assert client.post("/api/simplify", json=body).status_code == 422
