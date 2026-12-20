"""Download the audio of a YouTube video and convert it to 16 kHz mono WAV."""

from __future__ import annotations

import re
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

SAMPLE_RATE = 16000  # what the piano transcription model expects
MAX_DURATION_S = 30 * 60  # refuse very long videos (a whole livestream, a 10-hour mix)

ProgressFn = Callable[[float], None]


class DownloadError(Exception):
    pass


@dataclass
class DownloadResult:
    wav_path: Path
    title: str
    duration_s: float | None


def safe_filename(title: str | None, ext: str = ".mid") -> str:
    """A Windows-safe file name from a video title."""
    base = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", title or "").strip().rstrip(".")
    return (base[:120] or "transcription") + ext


def validate_url(url: str) -> str:
    url = url.strip()
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise DownloadError("Link tidak valid: harus diawali http:// atau https://")
    return url


def convert_to_wav(
    src: Path, dst: Path, start_s: float | None = None, end_s: float | None = None
) -> None:
    """Convert any audio file to 16 kHz mono WAV with ffmpeg, optionally trimmed."""
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-i", str(src)]
    if start_s:
        cmd += ["-ss", f"{start_s:.3f}"]
    if end_s:
        cmd += ["-to", f"{end_s:.3f}"]
    cmd += ["-ac", "1", "-ar", str(SAMPLE_RATE), "-vn", str(dst)]
    proc = subprocess.run(cmd, check=False, capture_output=True, text=True)
    if proc.returncode != 0:
        raise DownloadError(f"ffmpeg gagal: {proc.stderr.strip()[-500:]}")


def _ytdl(url: str, opts: dict, progress: ProgressFn | None) -> dict:
    """Run yt-dlp with the shared options; turn its errors into DownloadError."""
    import yt_dlp  # imported here so tests do not need it

    def hook(d: dict) -> None:
        if progress and d.get("status") == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate")
            if total:
                progress(min(d.get("downloaded_bytes", 0) / total, 1.0))

    opts = {
        **opts,
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "progress_hooks": [hook],
        "match_filter": yt_dlp.utils.match_filter_func(f"duration <= {MAX_DURATION_S}"),
    }
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            return ydl.extract_info(url, download=True)
    except yt_dlp.utils.DownloadError as e:
        msg = f"Gagal mengunduh: {e}"
        if "403" in str(e):
            msg += (
                " — YouTube menolak unduhan. Perbarui yt-dlp: "
                '.venv\\Scripts\\python.exe -m pip install -U "yt-dlp[default,deno]"'
            )
        raise DownloadError(msg) from e


def download_video(url: str, out_dir: Path, progress: ProgressFn | None = None) -> Path:
    """Video only, at most 480p (enough to see key colours), preferring H.264 which OpenCV
    always decodes. The whole video is kept; a trim is applied when analysing it."""
    url = validate_url(url)
    out_dir.mkdir(parents=True, exist_ok=True)
    opts = {
        "format": "bv*[height<=480][vcodec^=avc1]/bv*[height<=480]/b[height<=480]/wv*/w",
        "outtmpl": str(out_dir / "video.%(ext)s"),
    }
    _ytdl(url, opts, progress)
    found = [p for p in out_dir.glob("video.*") if p.suffix != ".part"]
    if not found:
        raise DownloadError("Video (gambar) tidak bisa diunduh.")
    return found[0]


def download_audio(
    url: str,
    out_dir: Path,
    progress: ProgressFn | None = None,
    start_s: float | None = None,
    end_s: float | None = None,
) -> DownloadResult:
    url = validate_url(url)
    out_dir.mkdir(parents=True, exist_ok=True)
    opts = {"format": "bestaudio/best", "outtmpl": str(out_dir / "source.%(ext)s")}
    info = _ytdl(url, opts, progress)

    if info is None:
        raise DownloadError("Video tidak bisa diunduh.")
    if info.get("_type") == "playlist":
        raise DownloadError("Link playlist tidak didukung; pakai link satu video.")

    sources = [p for p in out_dir.glob("source.*") if p.suffix not in (".part", ".wav")]
    if not sources:
        raise DownloadError(
            f"Video lebih dari {MAX_DURATION_S // 60} menit, atau unduhan gagal."
        )

    wav = out_dir / "audio.wav"
    convert_to_wav(sources[0], wav, start_s, end_s)
    sources[0].unlink(missing_ok=True)
    return DownloadResult(wav, info.get("title") or "untitled", info.get("duration"))
