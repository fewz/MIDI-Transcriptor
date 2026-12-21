"""From the model's MIDI (sound durations) to the files a job serves.

Order (docs/plans/video-durations-and-hands.md):
0. ghost notes (1-frame notes the model hears in chords) are dropped, from
   `result_sound.mid` too (ghosts.py);
1. video, if any: hand hints + key-press durations (never fatal: on failure, rules only);
2. key-press durations: video first, else the pedal rule (keypress.py);
3. hand split on the key-press notes (hands.py), with the video hints;
   after step 2 because the hand rules count keys held at once;
4. write `result.mid` (2 tracks), `result_single.mid` (1 track); `result_sound.mid` stays.
"""

from __future__ import annotations

import traceback
from pathlib import Path

from .ghosts import drop_ghosts
from .hands import LEFT, RIGHT, read_midi, separate, write_hands_midi
from .keypress import VIDEO_MIN_CONFIDENCE, duration_stats, sound_path_for, to_key_press, write_midi

VIDEO_NAMES = ("video.mp4", "video.webm", "video.mkv")


def single_path_for(midi_path: Path) -> Path:
    """result.mid -> result_single.mid (same notes, one track)."""
    return midi_path.with_name(f"{midi_path.stem}_single{midi_path.suffix}")


def find_video(job_dir: Path) -> Path | None:
    """The kept video of a job (any extension yt-dlp chose), or None."""
    for p in sorted(job_dir.glob("video.*")):
        if p.suffix not in (".part", ".ytdl", ".tmp"):
            return p
    return None


def finish_midi(
    sound_path: Path, midi_path: Path, video_path: Path | None = None, start_s: float | None = None
) -> dict:
    """Write midi_path (2 hand tracks) and its _single version from sound_path.
    Returns job info: hand source and message, counts, durations from the video."""
    raw, ccs = read_midi(sound_path)
    notes = drop_ghosts(raw)
    if len(notes) < len(raw):  # the "asli" download should not have them either
        tmp_sound = sound_path.with_suffix(".tmp")
        write_midi(notes, ccs, tmp_sound)
        tmp_sound.replace(sound_path)
    info: dict = {
        "note_count": len(notes),
        "ghost_notes_removed": len(raw) - len(notes),
        "hand_source": "rules",
        "hand_message": "Tidak ada video; tangan dan durasi dari aturan.",
        "video_duration_notes": 0,
    }
    hints, durations = {}, {}
    if video_path is not None and notes:
        try:
            from .video_hands import COLORS, analyse

            res = analyse(video_path, notes, start_s or 0.0)
            info["hand_message"] = res.message
            info["video_status"] = res.status
            if res.status == COLORS:
                hints = res.hints
                info["hand_source"] = "video"
            durations = {j: d for j, d in res.durations.items() if d[1] >= VIDEO_MIN_CONFIDENCE}
        except Exception as e:  # noqa: BLE001 - the video is a bonus; rules decide without it
            traceback.print_exc()
            info["hand_message"] = f"Video tidak bisa dibaca ({e}); dipakai aturan."
            info["video_status"] = "error"
    short = to_key_press(notes, ccs, durations)
    labels = separate(short, hints)
    info["video_duration_notes"] = len(durations)
    info["right_count"] = labels.count(RIGHT)
    info["left_count"] = labels.count(LEFT)
    info["durations"] = {"sound": duration_stats(notes), "keys": duration_stats(short)}

    tmp_hands, tmp_single = midi_path.with_suffix(".tmp"), single_path_for(midi_path).with_suffix(".tmp")
    write_hands_midi(short, labels, ccs, tmp_hands)
    write_midi(short, ccs, tmp_single)
    tmp_single.replace(single_path_for(midi_path))
    tmp_hands.replace(midi_path)
    return info


def ensure_finished(midi_path: Path, start_s: float | None = None) -> dict | None:
    """Bring a job made by an older version up to date, once, from what it has kept:
    - only result.mid (the model output): it becomes result_sound.mid;
    - no result_single.mid yet (made before hands were in the pipeline).
    Uses the kept video if there is one. Returns the new job info, or None if nothing
    was needed. On failure the files are left as they were."""
    sound = sound_path_for(midi_path)
    if not midi_path.exists() or (sound.exists() and single_path_for(midi_path).exists()):
        return None
    moved = False
    if not sound.exists():
        midi_path.replace(sound)
        moved = True
    try:
        return finish_midi(sound, midi_path, find_video(midi_path.parent), start_s)
    except Exception:
        if moved:
            sound.replace(midi_path)
        raise
