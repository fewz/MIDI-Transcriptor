"""Command-line test: YouTube URL (or a local audio file) -> MIDI.

Usage:
  .venv\\Scripts\\python.exe scripts\\url_to_midi.py <url-or-audio-file> [-o out.mid]
                                                    [--start 5] [--end 180]
                                                    [--no-video | --video file.mp4]

Writes out.mid (2 hand tracks, key-press durations), out_single.mid (1 track) and
out_sound.mid (the model output). For a YouTube link the video is downloaded too, to read
hands and durations from it; --no-video skips that (rules only).
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend.downloader import convert_to_wav, download_audio, download_video, safe_filename
from backend.keypress import sound_path_for
from backend.pipeline import finish_midi, single_path_for
from backend.transcriber import Transcriber


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    p.add_argument("source", help="YouTube link, or path to a local audio file")
    p.add_argument("-o", "--output", help="output .mid path (default: data/cli/<title>.mid)")
    p.add_argument("--start", type=float, help="start time in seconds")
    p.add_argument("--end", type=float, help="end time in seconds")
    p.add_argument("--no-video", action="store_true", help="do not download/read the video")
    p.add_argument("--video", help="local video file to read hands and durations from")
    args = p.parse_args()

    work = ROOT / "data" / "cli"
    work.mkdir(parents=True, exist_ok=True)

    t0 = time.time()
    src = Path(args.source)
    if src.exists():
        wav, title = work / "audio.wav", src.stem
        convert_to_wav(src, wav, args.start, args.end)
    else:
        print("Mengunduh audio ...", flush=True)
        res = download_audio(args.source, work, start_s=args.start, end_s=args.end)
        wav, title = res.wav_path, res.title
        print(f"  '{title}' ({res.duration_s or '?'} s) dalam {time.time() - t0:.1f} s")

    out = Path(args.output) if args.output else work / safe_filename(title)
    t1 = time.time()
    tr = Transcriber()
    print(f"Transkripsi di {tr.device} ...", flush=True)
    info = tr(wav, sound_path_for(out))
    print(f"  {info['note_count']} not dalam {time.time() - t1:.1f} s")

    video = Path(args.video) if args.video else None
    if video is None and not args.no_video and not src.exists():
        t2 = time.time()
        print("Mengunduh video (tangan dan durasi) ...", flush=True)
        try:
            video = download_video(args.source, work)
            print(f"  dalam {time.time() - t2:.1f} s")
        except Exception as e:  # noqa: BLE001 - rules decide without the video
            print(f"  gagal ({e}); dipakai aturan")
    t3 = time.time()
    fin = finish_midi(sound_path_for(out), out, video, args.start)
    d = fin["durations"]
    print(f"  {fin['hand_message']} ({time.time() - t3:.1f} s)")
    print(f"  kanan {fin['right_count']} / kiri {fin['left_count']} not; "
          f"durasi dari video: {fin['video_duration_notes']} not")
    print(f"  durasi median: {d['sound'].get('median_s')} s (bunyi) -> {d['keys'].get('median_s')} s (tekan tuts)")
    print(f"Selesai: {out}\n  1 track: {single_path_for(out)}\n  asli:    {sound_path_for(out)}")


if __name__ == "__main__":
    main()
