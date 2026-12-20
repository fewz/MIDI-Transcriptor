"""MIDI editor support: notes <-> JSON, saved versions, importing an uploaded .mid.

The browser never reads or writes MIDI files; it works on the JSON below and Python
(hands.py) does the files, so every saved file has the exact layout of result.mid
(track 1 Right Hand, track 2 Left Hand, pedal copied to both). See docs/plans/midi-editor.md.

Note JSON: {"pitch": 60, "start": 1.234, "end": 1.876, "velocity": 80, "hand": "R"}
Pedal JSON: {"time": 1.0, "control": 64, "value": 127} (sent along, written back unchanged).
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .hands import (
    LEFT,
    RIGHT,
    ControlChange,
    Note,
    _events_in_seconds,
    _parse,
    read_hand_tracks,
    read_midi,
    separate,
    write_hands_midi,
)

MAX_UPLOAD_BYTES = 5 * 1024 * 1024
MAX_NOTES = 50_000
MAX_NAME_LENGTH = 60
LOWEST, HIGHEST = 21, 108
MIN_NOTE_S = 0.01
_RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}


class VersionNameError(ValueError):
    """A bad version name; the message is shown to the user."""


def validate_version_name(name: str) -> str:
    """The name as stored (trimmed). Letters, digits, space, - and _; at most 60 characters."""
    name = (name or "").strip()
    if not name:
        raise VersionNameError("Nama tidak boleh kosong.")
    if len(name) > MAX_NAME_LENGTH:
        raise VersionNameError(f"Maksimal {MAX_NAME_LENGTH} karakter.")
    if not all(c.isalnum() or c in " -_" for c in name):
        raise VersionNameError("Hanya huruf, angka, spasi, - dan _.")
    if name.lower() in _RESERVED:
        raise VersionNameError("Nama ini tidak boleh dipakai.")
    return name


# ---- versions ---------------------------------------------------------------

_count_cache: dict[tuple[str, int, int], int] = {}


def _note_count(path: Path) -> int:
    st = path.stat()
    key = (str(path), st.st_mtime_ns, st.st_size)
    if key not in _count_cache:
        try:
            _count_cache[key] = len(read_hands_midi(path)[0])
        except Exception:  # noqa: BLE001 - an unreadable version is still listed
            _count_cache[key] = 0
    return _count_cache[key]


def find_version(versions_dir: Path, name: str) -> Path | None:
    """The file of a version (name compared case-insensitively), or None."""
    try:
        name = validate_version_name(name)
    except VersionNameError:
        return None
    if versions_dir.is_dir():
        for p in versions_dir.glob("*.mid"):
            if p.stem.lower() == name.lower():
                return p
    return None


def list_versions(versions_dir: Path) -> list[dict]:
    """Saved versions, newest first: name, note count, saved time (epoch seconds)."""
    if not versions_dir.is_dir():
        return []
    out = [
        {"name": p.stem, "notes": _note_count(p), "saved": p.stat().st_mtime}
        for p in versions_dir.glob("*.mid")
    ]
    return sorted(out, key=lambda v: v["saved"], reverse=True)


def save_version(
    versions_dir: Path,
    name: str,
    notes: list[Note],
    labels: list[str],
    ccs: list[ControlChange],
    overwrite: bool = False,
) -> dict:
    """Write versions/<name>.mid. Never touches any other file. A new name that exists
    raises FileExistsError; overwrite=True on a name that does not exist raises
    FileNotFoundError (so "Simpan" can only replace an earlier version)."""
    name = validate_version_name(name)
    existing = find_version(versions_dir, name)
    if overwrite:
        if existing is None:
            raise FileNotFoundError(name)
        target = existing
    else:
        if existing is not None:
            raise FileExistsError(name)
        target = versions_dir / f"{name}.mid"
    versions_dir.mkdir(parents=True, exist_ok=True)
    tmp = versions_dir / f".{target.stem}.tmp"
    try:
        write_hands_midi(notes, labels, ccs, tmp)
        tmp.replace(target)
    finally:
        tmp.unlink(missing_ok=True)
    return {"name": target.stem, "notes": len(notes), "saved": target.stat().st_mtime}


# ---- notes <-> JSON ---------------------------------------------------------


def read_hands_midi(path: Path) -> tuple[list[Note], list[str], list[ControlChange]]:
    """Notes with their hand, and the pedal, of a hands file (result.mid or a version).
    The hand comes from the track name ("Left Hand" / "Right Hand"), else from the order of
    the tracks that have notes. The pedal copy in each track is merged into one."""
    import mido

    mid = mido.MidiFile(str(path))
    tempo_map = [m for m in mid.tracks[0] if m.is_meta] if mid.tracks else []
    per_track: list[tuple[str, list[Note]]] = []
    for tr in mid.tracks:
        notes, _ = _parse(_events_in_seconds(mid, [mido.MidiTrack(tempo_map), tr]))
        if notes:
            per_track.append((tr.name.lower(), notes))
    pairs: list[tuple[Note, str]] = []
    for i, (tname, notes) in enumerate(per_track):
        if "left" in tname or "kiri" in tname:
            hand = LEFT
        elif "right" in tname or "kanan" in tname:
            hand = RIGHT
        else:
            hand = RIGHT if i == 0 else LEFT
        pairs += [(n, hand) for n in notes]
    pairs.sort(key=lambda p: (p[0].onset, p[0].pitch))
    _, all_ccs = read_midi(path)
    seen: set[tuple[int, int, int]] = set()
    ccs: list[ControlChange] = []
    for c in sorted(all_ccs, key=lambda c: c.time):
        key = (round(c.time * 1000), c.control, c.value)
        if key not in seen:
            seen.add(key)
            ccs.append(c)
    return [n for n, _ in pairs], [h for _, h in pairs], ccs


def notes_to_json(notes: list[Note], labels: list[str]) -> list[dict]:
    return [
        {
            "pitch": n.pitch,
            "start": round(n.onset, 3),
            "end": round(n.offset, 3),
            "velocity": n.velocity,
            "hand": h,
        }
        for n, h in zip(notes, labels, strict=True)
    ]


def pedal_to_json(ccs: list[ControlChange]) -> list[dict]:
    return [{"time": round(c.time, 3), "control": c.control, "value": c.value} for c in ccs]


def json_to_notes(items: list[dict]) -> tuple[list[Note], list[str]]:
    """Notes from validated JSON dicts (the pydantic models in app.py), sorted by start."""
    pairs = sorted(
        ((Note(i["start"], i["end"], i["pitch"], i["velocity"]), i["hand"]) for i in items),
        key=lambda p: (p[0].onset, p[0].pitch),
    )
    return [n for n, _ in pairs], [h for _, h in pairs]


def json_to_pedal(items: list[dict]) -> list[ControlChange]:
    return [ControlChange(i["time"], i["control"], i["value"]) for i in items]


# ---- upload -----------------------------------------------------------------


@dataclass
class Imported:
    notes: list[Note]
    labels: list[str]
    ccs: list[ControlChange]
    hand_source: str  # "tracks" or "rules"
    message: str


def _tracks_with_notes(path: Path) -> int:
    import mido

    mid = mido.MidiFile(str(path))
    tempo_map = [m for m in mid.tracks[0] if m.is_meta] if mid.tracks else []
    return sum(
        1
        for tr in mid.tracks
        if _parse(_events_in_seconds(mid, [mido.MidiTrack(tempo_map), tr]))[0]
    )


def import_midi(path: Path) -> Imported:
    """Notes, hands and pedal of an uploaded .mid. Raises ValueError with an Indonesian
    message when it is not MIDI or has no notes.
    Exactly 2 tracks with notes: they are the hands. Otherwise all notes are merged and
    split by the physical rules (hands.separate)."""
    try:
        notes, ccs = read_midi(path)
        tracks = _tracks_with_notes(path)
    except Exception as e:
        raise ValueError("Bukan file MIDI.") from e
    notes = [n for n in notes if LOWEST <= n.pitch <= HIGHEST]
    if not notes:
        raise ValueError("File tidak berisi not.")
    if len(notes) > MAX_NOTES:
        raise ValueError(f"File terlalu banyak not (maks. {MAX_NOTES}).")
    if tracks == 2:
        t_notes, t_labels = read_hand_tracks(path)
        pairs = [(n, h) for n, h in zip(t_notes, t_labels, strict=True) if LOWEST <= n.pitch <= HIGHEST]
        return Imported(
            [n for n, _ in pairs],
            [h for _, h in pairs],
            ccs,
            "tracks",
            "Tangan dari dua track di file yang diunggah.",
        )
    labels = separate(notes)
    why = "1 track" if tracks == 1 else f"{tracks} track"
    return Imported(notes, labels, ccs, "rules", f"File punya {why}; tangan dipisah dengan aturan.")
