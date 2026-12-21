import math
import struct
import time
import wave
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app import create_app
from backend.downloader import (
    DownloadError,
    DownloadResult,
    convert_to_wav,
    safe_filename,
    validate_url,
)
from backend.jobs import DONE, ERROR, JobManager


def write_sine(path: Path, seconds: float = 2.0, rate: int = 44100) -> None:
    with wave.open(str(path), "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(rate)
        frames = b"".join(
            struct.pack("<hh", v, v)
            for v in (int(8000 * math.sin(2 * math.pi * 440 * i / rate)) for i in range(int(seconds * rate)))
        )
        w.writeframes(frames)


def fake_download(url, out_dir, progress=None, start_s=None, end_s=None):
    if "fail" in url:
        raise DownloadError("boom")
    out_dir.mkdir(parents=True, exist_ok=True)
    if progress:
        progress(0.5)
    wav = out_dir / "audio.wav"
    write_sine(wav, seconds=0.2)
    DOWNLOADS.append(url)
    return DownloadResult(wav, 'Song: "A/B"', 12.0)


DOWNLOADS: list[str] = []
TRANSCRIBED: list[Path] = []


def fake_transcribe(wav_path, midi_path):
    """Like the model: writes notes ringing to the pedal-up (a different song each call)."""
    from backend.hands import ControlChange, Note
    from backend.keypress import write_midi

    if "broken" in midi_path.parent.name:
        raise RuntimeError("model crashed")
    TRANSCRIBED.append(wav_path)
    k = len(TRANSCRIBED) % 20
    notes = [Note(0.0, 3.0, 76 + k, 80), Note(0.5, 3.0, 74 + k, 80), Note(0.0, 3.0, 36, 80)]
    write_midi(notes, [ControlChange(0.0, 64, 127), ControlChange(3.0, 64, 0)], midi_path)
    return {"note_count": 3 + len(TRANSCRIBED)}


VIDEO_DOWNLOADS: list[str] = []


def fake_download_video(url, out_dir, progress=None):
    from tests.video_fixtures import noise_video

    if "novideo" in url:
        raise DownloadError("no video stream")
    VIDEO_DOWNLOADS.append(url)
    path = out_dir / "video.mp4"
    noise_video(path, seconds=1.0)
    return path


def wait_for(manager, job_id, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        job = manager.get(job_id)
        if job.status in (DONE, ERROR):
            return job
        time.sleep(0.02)
    raise AssertionError("job did not finish")


# ---- downloader -------------------------------------------------------------


def test_safe_filename():
    assert safe_filename('Song: "A/B"?') == "Song AB.mid"
    assert safe_filename(None) == "transcription.mid"
    assert safe_filename("...") == "transcription.mid"


@pytest.mark.parametrize("url", ["", "youtube.com/watch?v=x", "ftp://x/y", "javascript:alert(1)"])
def test_validate_url_rejects(url):
    with pytest.raises(DownloadError):
        validate_url(url)


def test_validate_url_accepts():
    assert validate_url("  https://youtu.be/abc ") == "https://youtu.be/abc"


def test_convert_to_wav_resamples_and_trims(tmp_path):
    src, dst = tmp_path / "in.wav", tmp_path / "out.wav"
    write_sine(src, seconds=3.0)
    convert_to_wav(src, dst, start_s=1.0, end_s=2.5)
    with wave.open(str(dst)) as w:
        assert w.getnchannels() == 1
        assert w.getframerate() == 16000
        assert abs(w.getnframes() / 16000 - 1.5) < 0.05


# ---- jobs -------------------------------------------------------------------


def test_job_runs_to_done_and_keeps_audio_as_flac(tmp_path):
    m = JobManager(tmp_path, fake_download, fake_transcribe)
    m.start()
    try:
        job = wait_for(m, m.submit("https://youtu.be/ok").id)
    finally:
        m.stop()
    assert job.status == DONE
    assert job.note_count == 3  # the notes in the file, counted after the ghost filter
    assert job.title == 'Song: "A/B"'
    assert job.download_name == "Song AB.mid"
    assert m.midi_path(job.id).exists()
    assert not (m.job_dir(job.id) / "audio.wav").exists()
    assert m.audio_path(job.id) == m.job_dir(job.id) / "audio.flac"
    # without a video downloader: hands and durations from the rules
    assert job.hand_source == "rules" and (job.right_count, job.left_count) == (2, 1)
    d = m.job_dir(job.id)
    assert {p.name for p in d.glob("result*.mid")} == {"result.mid", "result_single.mid", "result_sound.mid"}


def test_job_reads_and_keeps_video(tmp_path):
    m = JobManager(tmp_path, fake_download, fake_transcribe, download_video=fake_download_video)
    m.start()
    try:
        job = run_job(m)
        assert job.status == DONE, job.error
        assert m.video_path(job.id) == m.job_dir(job.id) / "video.mp4"
        assert job.hand_source == "rules"  # noise video: no keyboard found
        assert "Keyboard tidak ditemukan" in job.hand_message
        videos = len(VIDEO_DOWNLOADS)
        m.retranscribe(job.id)
        job = wait_for(m, job.id)
    finally:
        m.stop()
    assert job.status == DONE and len(VIDEO_DOWNLOADS) == videos  # rerun: video not downloaded


def test_video_download_failure_still_finishes_job(tmp_path):
    m = JobManager(tmp_path, fake_download, fake_transcribe, download_video=fake_download_video)
    m.start()
    try:
        job = wait_for(m, m.submit("https://youtu.be/novideo").id)
    finally:
        m.stop()
    assert job.status == DONE
    assert job.hand_source == "rules" and "Video tidak bisa diunduh" in job.hand_message


def test_job_without_video_skips_the_download(tmp_path):
    m = JobManager(tmp_path, fake_download, fake_transcribe, download_video=fake_download_video)
    m.start()
    try:
        videos = len(VIDEO_DOWNLOADS)
        job = wait_for(m, m.submit("https://youtu.be/ok", use_video=False).id)
        assert job.status == DONE, job.error
        assert m.video_path(job.id) is None and len(VIDEO_DOWNLOADS) == videos
        assert job.hand_source == "rules" and "bukan video Synthesia" in job.hand_message
        m.retranscribe(job.id)
        job = wait_for(m, job.id)
    finally:
        m.stop()
    assert job.status == DONE and len(VIDEO_DOWNLOADS) == videos
    assert "bukan video Synthesia" in job.hand_message


def run_job(m):
    return wait_for(m, m.submit("https://youtu.be/ok").id)


def test_retranscribe_uses_kept_audio_without_download(tmp_path):
    m = JobManager(tmp_path, fake_download, fake_transcribe)
    m.start()
    try:
        job = run_job(m)
        old = m.midi_path(job.id).read_bytes()
        downloads = len(DOWNLOADS)
        m.retranscribe(job.id)
        job = wait_for(m, job.id)
    finally:
        m.stop()
    assert job.status == DONE and job.error is None and not job.rerun
    assert len(DOWNLOADS) == downloads  # nothing downloaded again
    assert TRANSCRIBED[-1].name == "audio.flac"
    assert m.midi_path(job.id).read_bytes() != old  # replaced by the new result
    assert not (m.job_dir(job.id) / "result.new.mid").exists()


def test_failed_retranscribe_keeps_old_result(tmp_path):
    m = JobManager(tmp_path, fake_download, fake_transcribe)
    m.start()
    try:
        job = run_job(m)
        old = m.midi_path(job.id).read_bytes()
        # make the next transcription fail: fake_transcribe fails in a "broken" folder
        broken = m.job_dir(job.id).with_name(job.id + "-broken")
        m.job_dir(job.id).rename(broken)
        m.job_dir = lambda job_id: broken if job_id == job.id else tmp_path / "jobs" / job_id
        m.retranscribe(job.id)
        job = wait_for(m, job.id)
    finally:
        m.stop()
    assert job.status == DONE
    assert job.error.startswith("Transkripsi ulang gagal")
    assert m.midi_path(job.id).read_bytes() == old


def test_retranscribe_refused_without_audio_or_unknown_job(tmp_path):
    m = JobManager(tmp_path, fake_download, fake_transcribe)
    m.start()
    try:
        job = run_job(m)
    finally:
        m.stop()
    m.audio_path(job.id).unlink()  # like a job made before audio was kept
    with pytest.raises(ValueError):
        m.retranscribe(job.id)
    with pytest.raises(KeyError):
        m.retranscribe("nope")


def test_job_error_is_reported(tmp_path):
    m = JobManager(tmp_path, fake_download, fake_transcribe)
    m.start()
    try:
        job = wait_for(m, m.submit("https://youtu.be/fail").id)
    finally:
        m.stop()
    assert job.status == ERROR
    assert job.error == "boom"


def test_history_survives_restart_and_running_jobs_become_errors(tmp_path):
    m = JobManager(tmp_path, fake_download, fake_transcribe)
    queued = m.submit("https://youtu.be/never-run")  # worker never started
    m2 = JobManager(tmp_path, fake_download, fake_transcribe)
    job = m2.get(queued.id)
    assert job is not None and job.status == ERROR


# ---- API --------------------------------------------------------------------


@pytest.fixture
def client(tmp_path):
    m = JobManager(tmp_path, fake_download, fake_transcribe)
    with TestClient(create_app(m)) as c:
        c.manager = m
        yield c


def test_api_use_video_flag(client):
    default = client.post("/api/jobs", json={"url": "https://youtu.be/ok"}).json()
    off = client.post("/api/jobs", json={"url": "https://youtu.be/ok", "use_video": False}).json()
    assert default["use_video"] is True and off["use_video"] is False
    for job in (default, off):
        wait_for(client.manager, job["id"])
    assert client.manager.get(off["id"]).use_video is False


def test_health(client):
    assert client.get("/health").json() == {"ok": True}


def test_api_flow(client):
    r = client.post("/api/jobs", json={"url": "https://youtu.be/ok", "start_s": 5, "end_s": 60})
    assert r.status_code == 201
    job_id = r.json()["id"]
    wait_for(client.manager, job_id)

    job = client.get(f"/api/jobs/{job_id}").json()
    assert job["status"] == "done"
    assert job["midi_url"] == f"/api/jobs/{job_id}/midi"
    assert [j["id"] for j in client.get("/api/jobs").json()] == [job_id]

    midi = client.get(f"/api/jobs/{job_id}/midi?download=true")
    assert midi.status_code == 200
    assert midi.content.startswith(b"MThd")
    assert "Song%20AB.mid" in midi.headers["content-disposition"]


def test_api_midi_variants_and_old_job_conversion(client):
    from backend.hands import ControlChange, Note, read_midi
    from backend.keypress import write_midi

    job_id = client.post("/api/jobs", json={"url": "https://youtu.be/ok"}).json()["id"]
    wait_for(client.manager, job_id)
    # an old job: result.mid is the model output, two notes ringing to the pedal-up at 3 s
    midi = client.manager.midi_path(job_id)
    from backend.keypress import sound_path_for
    from backend.pipeline import single_path_for

    sound_path_for(midi).unlink()
    single_path_for(midi).unlink()
    write_midi([Note(0.0, 3.0, 76, 80), Note(0.5, 3.0, 74, 80)],
               [ControlChange(0.0, 64, 127), ControlChange(3.0, 64, 0)], midi)

    keys = client.get(f"/api/jobs/{job_id}/midi")
    sound = client.get(f"/api/jobs/{job_id}/midi?variant=sound&download=true")
    assert keys.status_code == sound.status_code == 200
    assert "Song%20AB%20%28asli%29.mid" in sound.headers["content-disposition"]
    (midi.parent / "k.mid").write_bytes(keys.content)
    (midi.parent / "s.mid").write_bytes(sound.content)
    k_ends = sorted(round(n.offset, 2) for n in read_midi(midi.parent / "k.mid")[0])
    s_ends = sorted(round(n.offset, 2) for n in read_midi(midi.parent / "s.mid")[0])
    assert k_ends == [0.5, 3.0]
    assert s_ends == [3.0, 3.0]
    single = client.get(f"/api/jobs/{job_id}/midi?variant=single&download=true")
    assert "%281%20track%29.mid" in single.headers["content-disposition"]
    assert client.get(f"/api/jobs/{job_id}").json()["hand_source"] == "rules"  # info stored
    assert client.get(f"/api/jobs/{job_id}/midi?variant=bad").status_code == 422


def test_api_retranscribe(client):
    job_id = client.post("/api/jobs", json={"url": "https://youtu.be/ok"}).json()["id"]
    wait_for(client.manager, job_id)
    assert client.get(f"/api/jobs/{job_id}").json()["can_retranscribe"] is True
    r = client.post(f"/api/jobs/{job_id}/retranscribe")
    assert r.status_code == 200
    assert wait_for(client.manager, job_id).status == "done"
    client.manager.audio_path(job_id).unlink()
    assert client.get(f"/api/jobs/{job_id}").json()["can_retranscribe"] is False
    assert client.post(f"/api/jobs/{job_id}/retranscribe").status_code == 409
    assert client.post("/api/jobs/nope/retranscribe").status_code == 404


def test_api_delete_removes_job_and_files(client):
    job_id = client.post("/api/jobs", json={"url": "https://youtu.be/ok"}).json()["id"]
    wait_for(client.manager, job_id)
    folder = client.manager.job_dir(job_id)
    assert client.manager.midi_path(job_id).exists()
    assert client.delete(f"/api/jobs/{job_id}").status_code == 204
    assert not folder.exists()  # MIDI files, audio and job.json are gone
    assert client.get(f"/api/jobs/{job_id}").status_code == 404
    assert client.get("/api/jobs").json() == []
    assert client.delete(f"/api/jobs/{job_id}").status_code == 404
    # and it does not come back after a restart
    assert JobManager(folder.parent.parent, fake_download, fake_transcribe).get(job_id) is None


def test_delete_refused_while_running(tmp_path):
    m = JobManager(tmp_path, fake_download, fake_transcribe)
    queued = m.submit("https://youtu.be/never-run")  # worker never started
    with pytest.raises(ValueError):
        m.delete(queued.id)
    assert m.job_dir(queued.id).exists()


def test_api_rejects_bad_input(client):
    assert client.post("/api/jobs", json={"url": "not a url"}).status_code == 400
    r = client.post("/api/jobs", json={"url": "https://youtu.be/x", "start_s": 50, "end_s": 10})
    assert r.status_code == 400
    assert client.post("/api/jobs", json={"url": "https://youtu.be/x", "start_s": -1}).status_code == 422
    assert client.get("/api/jobs/nope").status_code == 404
    assert client.get("/api/jobs/nope/midi").status_code == 404


# ---- editor: versions and uploads (docs/plans/midi-editor.md) -----------------


def make_midi_file(path: Path, tracks: list[tuple[str, list[tuple[float, float, int]]]]) -> None:
    """A type-1 MIDI file made with mido: a tempo track, then one track per entry."""
    import mido

    mid = mido.MidiFile(type=1, ticks_per_beat=480)
    meta = mido.MidiTrack([mido.MetaMessage("set_tempo", tempo=500_000, time=0)])
    mid.tracks.append(meta)
    for name, notes in tracks:
        events = []
        for on, off, pitch in notes:
            events.append((round(on * 960), 1, mido.Message("note_on", note=pitch, velocity=70)))
            events.append((round(off * 960), 0, mido.Message("note_off", note=pitch, velocity=0)))
        events.sort(key=lambda e: (e[0], e[1]))
        tr = mido.MidiTrack([mido.MetaMessage("track_name", name=name, time=0)])
        last = 0
        for tick, _, msg in events:
            tr.append(msg.copy(time=tick - last))
            last = tick
        mid.tracks.append(tr)
    mid.save(str(path))


@pytest.fixture
def editor(tmp_path):
    m = JobManager(tmp_path, fake_download, fake_transcribe)
    m.start()
    with TestClient(create_app(m)) as client:
        job = run_job(m)
        yield client, m, job
    m.stop()


def version_body(name="edit 1", **kw):
    notes = [
        {"pitch": 60, "start": 0.5, "end": 1.25, "velocity": 80, "hand": "R"},
        {"pitch": 40, "start": 0.0, "end": 2.0, "velocity": 64, "hand": "L"},
    ]
    return {"name": name, "notes": notes, "pedal": [{"time": 0.0, "control": 64, "value": 127}], **kw}


def test_notes_json_round_trip_keeps_notes_hands_and_pedal(editor):
    client, _m, job = editor
    original = client.get(f"/api/jobs/{job.id}/notes").json()
    assert {n["hand"] for n in original["notes"]} == {"R", "L"}
    assert original["pedal"] and original["version"] is None
    body = {"name": "again", "notes": original["notes"], "pedal": original["pedal"]}
    assert client.post(f"/api/jobs/{job.id}/versions", json=body).status_code == 201
    saved = client.get(f"/api/jobs/{job.id}/notes", params={"version": "again"}).json()
    assert saved["version"] == "again" and len(saved["pedal"]) == len(original["pedal"])
    assert len(saved["notes"]) == len(original["notes"])
    for a, b in zip(original["notes"], saved["notes"], strict=True):
        assert (a["pitch"], a["velocity"], a["hand"]) == (b["pitch"], b["velocity"], b["hand"])
        assert abs(a["start"] - b["start"]) < 0.001 and abs(a["end"] - b["end"]) < 0.001


def test_saving_a_version_leaves_the_original_files_unchanged(editor):
    client, m, job = editor
    d = m.job_dir(job.id)
    before = {p.name: p.read_bytes() for p in d.glob("result*.mid")}
    assert client.post(f"/api/jobs/{job.id}/versions", json=version_body()).status_code == 201
    assert {p.name: p.read_bytes() for p in d.glob("result*.mid")} == before
    assert (d / "versions" / "edit 1.mid").exists()
    listed = client.get(f"/api/jobs/{job.id}/versions").json()
    assert [(v["name"], v["notes"]) for v in listed] == [("edit 1", 2)]
    assert client.get(f"/api/jobs/{job.id}").json()["versions"][0]["name"] == "edit 1"
    r = client.get(f"/api/jobs/{job.id}/versions/edit 1/midi", params={"download": True})
    assert r.status_code == 200 and "edit%201.mid" in r.headers["content-disposition"]


def test_version_name_rules(editor):
    client, _m, job = editor
    url = f"/api/jobs/{job.id}/versions"
    assert client.post(url, json=version_body("edit 1")).status_code == 201
    r = client.post(url, json=version_body("EDIT 1"))  # same name, other case
    assert r.status_code == 409 and "sudah dipakai" in r.json()["detail"]
    for bad in ["../x", "", "   ", "a" * 61, "a/b", "con"]:
        assert client.post(url, json=version_body(bad)).status_code == 400, bad
    assert client.post(url, json=version_body("a" * 60)).status_code == 201
    assert client.get(f"/api/jobs/{job.id}/notes", params={"version": "../result"}).status_code == 404


def test_overwrite_only_replaces_an_existing_version(editor):
    client, m, job = editor
    url = f"/api/jobs/{job.id}/versions"
    assert client.post(url, json=version_body("v", overwrite=True)).status_code == 404
    client.post(url, json=version_body("v"))
    body = version_body("v", overwrite=True)
    body["notes"] = body["notes"][:1]
    assert client.post(url, json=body).status_code == 201
    assert client.get(url).json()[0]["notes"] == 1
    assert not (m.job_dir(job.id) / "versions" / "result.mid").exists()


def test_invalid_notes_are_refused(editor):
    client, _m, job = editor
    url = f"/api/jobs/{job.id}/versions"
    good = version_body()["notes"][0]
    for bad in (
        {**good, "pitch": 200},
        {**good, "start": 2.0, "end": 1.0},
        {**good, "velocity": 0},
        {**good, "hand": "X"},
        {**good, "start": -1.0},
    ):
        body = {"name": "x", "notes": [bad]}
        assert client.post(url, json=body).status_code == 422
    assert client.post(url, json={"name": "x", "notes": []}).status_code == 400
    assert client.get(f"/api/jobs/{job.id}/versions").json() == []


def test_upload_two_tracks_keep_their_hands_even_with_swapped_names(tmp_path):
    src = tmp_path / "two.mid"
    # the track called "Left" comes first and has the HIGH notes, so names, not order, decide
    make_midi_file(src, [("Left", [(0.0, 1.0, 80), (1.0, 2.0, 82)]), ("Right", [(0.0, 1.0, 40)])])
    m = JobManager(tmp_path / "d", fake_download, fake_transcribe)
    with TestClient(create_app(m)) as client:
        r = client.post("/api/uploads", content=src.read_bytes(), headers={"X-Filename": "Two%20hands.mid"})
        assert r.status_code == 201, r.text
        job = r.json()
        assert job["source"] == "upload" and job["status"] == "done" and job["title"] == "Two hands"
        assert (job["right_count"], job["left_count"]) == (1, 2)
        assert not job["can_retranscribe"] and "dua track" in job["hand_message"]
        notes = client.get(f"/api/jobs/{job['id']}/notes").json()["notes"]
        assert {(n["pitch"], n["hand"]) for n in notes} == {(80, "L"), (82, "L"), (40, "R")}
        assert (m.job_dir(job["id"]) / "original_upload.mid").read_bytes() == src.read_bytes()


def test_upload_one_track_is_split_by_the_rules(tmp_path):
    src = tmp_path / "one.mid"
    make_midi_file(src, [("Piano", [(0.0, 1.0, 36), (0.0, 1.0, 84), (1.0, 2.0, 38), (1.0, 2.0, 86)])])
    m = JobManager(tmp_path / "d", fake_download, fake_transcribe)
    with TestClient(create_app(m)) as client:
        r = client.post("/api/uploads", content=src.read_bytes(), headers={"X-Filename": "one.mid"})
        assert r.status_code == 201, r.text
        job = r.json()
        assert job["hand_source"] == "rules" and (job["right_count"], job["left_count"]) == (2, 2)
        notes = client.get(f"/api/jobs/{job['id']}/notes").json()["notes"]
        assert {n["pitch"] for n in notes if n["hand"] == "L"} == {36, 38}
        # the single-track variant exists, a "sound" variant does not (falls back to the hands file)
        assert client.get(f"/api/jobs/{job['id']}/midi", params={"variant": "single"}).status_code == 200


def test_upload_errors(tmp_path):
    m = JobManager(tmp_path / "d", fake_download, fake_transcribe)
    with TestClient(create_app(m)) as client:
        r = client.post("/api/uploads", content=b"this is not midi at all", headers={"X-Filename": "x.mid"})
        assert r.status_code == 400 and "MIDI" in r.json()["detail"]
        empty = tmp_path / "empty.mid"
        make_midi_file(empty, [("Piano", [])])
        r = client.post("/api/uploads", content=empty.read_bytes(), headers={"X-Filename": "e.mid"})
        assert r.status_code == 400 and "tidak berisi not" in r.json()["detail"]
        r = client.post("/api/uploads", content=b"MThd" + b"\0" * (5 * 1024 * 1024), headers={"X-Filename": "big.mid"})
        assert r.status_code == 413
        assert client.post("/api/uploads", content=b"").status_code == 400
        assert client.get("/api/jobs").json() == []  # nothing left behind
        assert list((tmp_path / "d" / "jobs").iterdir()) == []


def test_upload_job_is_listed_not_retranscribable_and_never_upgraded(tmp_path):
    src = tmp_path / "up.mid"
    make_midi_file(src, [("Piano", [(0.0, 1.0, 60), (1.0, 2.0, 64)])])
    m = JobManager(tmp_path / "d", fake_download, fake_transcribe)
    with TestClient(create_app(m)) as client:
        job = client.post("/api/uploads", content=src.read_bytes(), headers={"X-Filename": "up.mid"}).json()
        assert [j["id"] for j in client.get("/api/jobs").json()] == [job["id"]]
        assert client.post(f"/api/jobs/{job['id']}/retranscribe").status_code == 409
        d = m.job_dir(job["id"])
        before = (d / "result.mid").read_bytes()
        assert client.get(f"/api/jobs/{job['id']}/midi").status_code == 200
        assert (d / "result.mid").read_bytes() == before and not (d / "result_sound.mid").exists()
    # it survives a restart as an upload
    assert JobManager(tmp_path / "d", fake_download, fake_transcribe).get(job["id"]).source == "upload"
