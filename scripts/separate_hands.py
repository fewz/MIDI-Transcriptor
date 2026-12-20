"""Split a transcribed MIDI into right and left hand.

Usage:
  .venv\\Scripts\\python.exe scripts\\separate_hands.py result.mid [-o hands.mid]
        [--video <file-or-youtube-link>] [--start 12.5] [--debug DIR]
  .venv\\Scripts\\python.exe scripts\\separate_hands.py --eval truth.mid
        (truth.mid already has the hands on two tracks: merge, split again, print accuracy)

--video: read the hand colours from the video first; without colours the rules decide.
--start: the audio was trimmed to start at this second of the video.
--debug: save a picture of the detected keyboard and a piano roll coloured by hand.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend.hands import LEFT, accuracy, read_hand_tracks, read_midi, separate, write_hands_midi


def save_debug(debug: Path, video: Path | None, notes, labels) -> None:
    import cv2
    import numpy as np

    debug.mkdir(parents=True, exist_ok=True)
    if video is not None:
        from backend.video_hands import detect_keyboard, median_frame

        med = median_frame(video)
        kb = detect_keyboard(med)
        img = med.copy()
        if kb is not None:
            cv2.rectangle(img, (0, kb.top), (img.shape[1] - 1, kb.bottom), (0, 255, 255), 1)
            cv2.line(img, (0, kb.white_top), (img.shape[1] - 1, kb.white_top), (0, 200, 255), 1)
            for pitch, x, black in kb.keys(clip=False):
                y = kb.top + 4 if black else kb.bottom - 4
                cv2.circle(img, (round(x), y), 2, (0, 0, 255) if black else (255, 0, 0), -1)
                if pitch % 12 == 0:
                    cv2.putText(img, f"C{pitch // 12}", (round(x) - 6, kb.top - 4),
                                cv2.FONT_HERSHEY_SIMPLEX, 0.3, (0, 255, 255), 1)
        cv2.imwrite(str(debug / "keyboard.png"), img)

    # piano roll of the first 40 s: right hand green, left hand blue
    span = 40.0
    px_s, px_key, lo, hi = 30, 4, 21, 108
    roll = np.full(((hi - lo + 1) * px_key, int(span * px_s)), 25, np.uint8)
    roll = cv2.cvtColor(roll, cv2.COLOR_GRAY2BGR)
    for p in range(lo, hi + 1):
        if p % 12 == 0:
            y = (hi - p) * px_key
            cv2.line(roll, (0, y), (roll.shape[1], y), (60, 60, 60), 1)
            cv2.putText(roll, f"C{p // 12 - 1}", (2, y - 1), cv2.FONT_HERSHEY_SIMPLEX, 0.3, (120, 120, 120), 1)
    for n, lab in zip(notes, labels, strict=True):
        if n.onset > span:
            break
        y = (hi - n.pitch) * px_key
        c = (230, 140, 40) if lab == LEFT else (80, 200, 80)
        cv2.rectangle(roll, (int(n.onset * px_s), y), (max(int(n.offset * px_s) - 1, int(n.onset * px_s) + 1), y + px_key - 1), c, -1)
    cv2.imwrite(str(debug / "roll.png"), roll)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    ap.add_argument("midi", nargs="?")
    ap.add_argument("-o", "--output")
    ap.add_argument("--video")
    ap.add_argument("--start", type=float, default=0.0)
    ap.add_argument("--debug")
    ap.add_argument("--eval", metavar="TRUTH_MID")
    args = ap.parse_args()

    if args.eval:
        notes, truth = read_hand_tracks(Path(args.eval))
        t0 = time.time()
        pred = separate(notes)
        print(f"{len(notes)} not, akurasi {accuracy(pred, truth):.1%} ({time.time() - t0:.1f} s)")
        return
    if not args.midi:
        ap.error("berikan file MIDI, atau --eval")

    notes, ccs = read_midi(Path(args.midi))
    hints, video = {}, None
    if args.video:
        from backend.downloader import download_video
        from backend.video_hands import analyse

        video = Path(args.video)
        if not video.exists():
            print("Mengunduh video ...", flush=True)
            video = download_video(args.video, ROOT / "data" / "cli")
        t0 = time.time()
        res = analyse(video, notes, args.start)
        print(f"Video: {res.message} ({time.time() - t0:.1f} s)")
        print(json.dumps(res.details, indent=2, ensure_ascii=False))
        hints = res.hints

    t0 = time.time()
    labels = separate(notes, hints)
    print(f"Kanan {labels.count('R')} not, kiri {labels.count('L')} not ({time.time() - t0:.1f} s)")
    out = Path(args.output) if args.output else Path(args.midi).with_name(Path(args.midi).stem + "_hands.mid")
    write_hands_midi(notes, labels, ccs, out)
    print(f"Selesai: {out}")
    if args.debug:
        save_debug(Path(args.debug), video, notes, labels)
        print(f"Gambar debug: {args.debug}")


if __name__ == "__main__":
    main()
