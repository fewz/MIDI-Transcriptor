"""Remove ghost notes (see backend/ghosts.py) from jobs transcribed before the filter.

Usage:
  .venv\\Scripts\\python.exe scripts\\remove_ghosts.py           (only count them)
  .venv\\Scripts\\python.exe scripts\\remove_ghosts.py --apply   (clean the jobs)

--apply makes result_sound.mid, result.mid and result_single.mid again from the kept
model output (and the kept video, for the hands), like a new job. Saved versions
(versions/) and uploaded MIDI are not touched. Stop the server first: it keeps job.json
in memory and would write the old note count back.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend.ghosts import is_ghost
from backend.hands import read_midi
from backend.jobs import INFO_FIELDS
from backend.pipeline import find_video, finish_midi

JOBS = ROOT / "data" / "jobs"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--apply", action="store_true", help="clean the jobs (default: only count)")
    args = ap.parse_args()
    sys.stdout.reconfigure(errors="replace")  # video titles with characters the console lacks
    total = 0
    for job_file in sorted(JOBS.glob("*/job.json")):
        d = job_file.parent
        job = json.loads(job_file.read_text("utf-8"))
        sound = d / "result_sound.mid"
        if job.get("source") == "upload" or job.get("status") != "done" or not sound.exists():
            continue
        notes, _ = read_midi(sound)
        ghosts = sum(is_ghost(n) for n in notes)
        total += ghosts
        print(f"{d.name}  {ghosts:4d} not bayangan dari {len(notes)}  {job.get('title') or ''}", flush=True)
        if not args.apply or ghosts == 0:
            continue
        info = finish_midi(sound, d / "result.mid", find_video(d) if job.get("use_video", True) else None, job.get("start_s"))
        job.update({k: info.get(k) for k in INFO_FIELDS}, note_count=info["note_count"])
        tmp = d / "job.json.tmp"
        tmp.write_text(json.dumps(job, ensure_ascii=False, indent=2), "utf-8")
        tmp.replace(job_file)
        print(f"    dibersihkan: {info['ghost_notes_removed']} dihapus, tangan dari {info['hand_source']}", flush=True)
    print(f"Total not bayangan: {total}" + ("" if args.apply else "  (jalankan dengan --apply untuk menghapus)"))


if __name__ == "__main__":
    main()
