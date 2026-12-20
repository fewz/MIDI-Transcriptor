"""Key-press durations: apply the rules of backend/keypress.py and show the effect.

Usage:
  .venv\\Scripts\\python.exe scripts\\key_press.py in.mid -o out.mid   one file
  .venv\\Scripts\\python.exe scripts\\key_press.py --jobs              stats for every job
  .venv\\Scripts\\python.exe scripts\\key_press.py --jobs --write      rewrite every job's
                                                    result.mid / result_single.mid from
                                                    result_sound.mid and the kept video
                                                    (after tuning the constants)
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend.hands import read_midi
from backend.keypress import duration_stats, sound_path_for, to_key_press, write_midi
from backend.pipeline import ensure_finished, find_video, finish_midi


def fmt(s: dict) -> str:
    return f"median {s['median_s']:.2f} s, p90 {s['p90_s']:.2f} s, >1 s {s['over_1s_pct']:.0f}%"


def report(name: str, sound: Path) -> None:
    notes, ccs = read_midi(sound)
    before, after = duration_stats(notes), duration_stats(to_key_press(notes, ccs))
    print(f"{name}\n  bunyi:      {fmt(before)}\n  tekan tuts: {fmt(after)}  (aturan pedal saja)")


def main() -> None:
    sys.stdout.reconfigure(errors="replace")  # titles with emoji on a cp1252 console
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    p.add_argument("input", nargs="?", help="MIDI with sound durations (model output)")
    p.add_argument("-o", "--output", help="write the key-press MIDI here")
    p.add_argument("--jobs", action="store_true", help="every job in data/jobs")
    p.add_argument("--write", action="store_true", help="with --jobs: rewrite result.mid")
    args = p.parse_args()

    if args.jobs:
        for d in sorted((ROOT / "data" / "jobs").iterdir()):
            midi = d / "result.mid"
            if not midi.exists():
                continue
            job = json.loads((d / "job.json").read_text(encoding="utf-8"))
            title = job.get("title") or d.name
            if args.write and ensure_finished(midi, job.get("start_s")) is None:
                info = finish_midi(sound_path_for(midi), midi, find_video(d), job.get("start_s"))
                print(f"  ditulis ulang; tangan: {info['hand_source']}, durasi dari video: "
                      f"{info['video_duration_notes']} not")
            sound = sound_path_for(midi)
            report(title, sound if sound.exists() else midi)
        return
    if not args.input:
        p.error("give a MIDI file or --jobs")
    src = Path(args.input)
    report(src.name, src)
    if args.output:
        notes, ccs = read_midi(src)
        write_midi(to_key_press(notes, ccs), ccs, Path(args.output))
        print(f"Ditulis: {args.output}")


if __name__ == "__main__":
    main()
