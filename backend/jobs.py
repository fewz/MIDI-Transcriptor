"""Background job queue: one worker thread, because there is one GPU.

Each job lives in data/jobs/<id>/ with
- job.json (status), so the history survives a server restart;
- audio.flac and video.* (the downloads, kept so the job can be transcribed again without
  downloading);
- result_sound.mid (the model output), result.mid (2 hand tracks, key-press durations)
  and result_single.mid (the same in 1 track); see pipeline.py.
"""

from __future__ import annotations

import json
import queue
import shutil
import threading
import time
import traceback
import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Protocol

from .downloader import DownloadResult, safe_filename
from .editing import import_midi
from .hands import write_hands_midi
from .keypress import sound_path_for, write_midi
from .pipeline import find_video, finish_midi, single_path_for


class Downloader(Protocol):
    def __call__(
        self,
        url: str,
        out_dir: Path,
        progress: Callable[[float], None] | None = None,
        start_s: float | None = None,
        end_s: float | None = None,
    ) -> DownloadResult: ...


class VideoDownloader(Protocol):
    def __call__(
        self, url: str, out_dir: Path, progress: Callable[[float], None] | None = None
    ) -> Path: ...


class TranscribeFn(Protocol):
    """Writes the model output (sound durations) to midi_path."""

    def __call__(self, wav_path: Path, midi_path: Path) -> dict: ...


class FinishFn(Protocol):
    def __call__(
        self, sound_path: Path, midi_path: Path, video_path: Path | None, start_s: float | None
    ) -> dict: ...


# Statuses, in order.
QUEUED, DOWNLOADING, TRANSCRIBING, READING_VIDEO, DONE, ERROR = (
    "queued",
    "downloading",
    "transcribing",
    "reading_video",
    "done",
    "error",
)
ACTIVE = (QUEUED, DOWNLOADING, TRANSCRIBING, READING_VIDEO)
NO_VIDEO_MESSAGE = "Video tidak diunduh (bukan video Synthesia); dipakai aturan."
INFO_FIELDS = ("hand_source", "hand_message", "video_duration_notes", "right_count", "left_count")


@dataclass
class Job:
    id: str
    url: str
    start_s: float | None = None
    end_s: float | None = None
    use_video: bool = True  # False: not a Synthesia-style video, skip the video download
    status: str = QUEUED
    progress: float = 0.0  # 0..1 within the current status
    title: str | None = None
    duration_s: float | None = None
    note_count: int | None = None
    error: str | None = None
    rerun: bool = False  # transcribe again from the kept audio, no download
    queued_at: float | None = None  # when a rerun was queued (queue order; else `created`)
    # from pipeline.finish_midi
    hand_source: str | None = None  # "video" or "rules"
    hand_message: str | None = None
    video_duration_notes: int | None = None  # notes whose duration came from the video
    right_count: int | None = None
    left_count: int | None = None
    created: float = field(default_factory=time.time)
    finished: float | None = None
    source: str = "youtube"  # "upload": a .mid uploaded by the user (no audio, never retranscribed)

    @property
    def download_name(self) -> str:
        return safe_filename(self.title)


class JobManager:
    def __init__(
        self,
        data_dir: Path,
        download: Downloader,
        transcribe: TranscribeFn,
        download_video: VideoDownloader | None = None,
        finish: FinishFn = finish_midi,
    ):
        self.jobs_dir = data_dir / "jobs"
        self.jobs_dir.mkdir(parents=True, exist_ok=True)
        self._download = download
        self._download_video = download_video
        self._transcribe = transcribe
        self._finish_fn = finish
        self._jobs: dict[str, Job] = {}
        self._lock = threading.Lock()
        self._queue: queue.Queue[str | None] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._load_existing()

    # ---- persistence -------------------------------------------------------

    def job_dir(self, job_id: str) -> Path:
        return self.jobs_dir / job_id

    def midi_path(self, job_id: str) -> Path:
        return self.job_dir(job_id) / "result.mid"

    def versions_dir(self, job_id: str) -> Path:
        """Every "Simpan sebagai" of the editor; the original files are never written."""
        return self.job_dir(job_id) / "versions"

    def audio_path(self, job_id: str) -> Path | None:
        """The kept audio of a job, or None (jobs made before audio was kept)."""
        for name in ("audio.flac", "audio.wav"):
            p = self.job_dir(job_id) / name
            if p.exists():
                return p
        return None

    def video_path(self, job_id: str) -> Path | None:
        return find_video(self.job_dir(job_id))

    def _save(self, job: Job) -> None:
        d = self.job_dir(job.id)
        d.mkdir(parents=True, exist_ok=True)
        tmp = d / "job.json.tmp"
        tmp.write_text(json.dumps(asdict(job), ensure_ascii=False, indent=2), "utf-8")
        tmp.replace(d / "job.json")

    def _load_existing(self) -> None:
        for f in self.jobs_dir.glob("*/job.json"):
            try:
                job = Job(**json.loads(f.read_text("utf-8")))
            except (ValueError, TypeError):
                continue
            if job.status not in (DONE, ERROR):
                # The server stopped while this job was running.
                job.status, job.error = ERROR, "Server berhenti sebelum job selesai."
                if job.rerun and self.midi_path(job.id).exists():
                    job.status = DONE  # the old result is still there
                job.rerun = False
                self._save(job)
            self._jobs[job.id] = job

    # ---- public API --------------------------------------------------------

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, daemon=True, name="jobs")
            self._thread.start()

    def stop(self) -> None:
        if self._thread is not None:
            self._queue.put(None)
            self._thread.join(timeout=5)
            self._thread = None

    def submit(
        self,
        url: str,
        start_s: float | None = None,
        end_s: float | None = None,
        use_video: bool = True,
    ) -> Job:
        job = Job(
            id=uuid.uuid4().hex[:12], url=url.strip(), start_s=start_s, end_s=end_s, use_video=use_video
        )
        with self._lock:
            self._jobs[job.id] = job
            self._save(job)
        self._queue.put(job.id)
        return job

    def add_upload(self, filename: str, data: bytes) -> Job:
        """A job from an uploaded .mid: done at once, never queued. The bytes are kept as
        original_upload.mid; result.mid (hands) and result_single.mid are made from them.
        Raises ValueError (Indonesian message) when it is not MIDI or has no notes."""
        stem = Path(filename.replace("\\", "/")).stem.strip()[:100] or "Upload MIDI"
        job = Job(id=uuid.uuid4().hex[:12], url="", title=stem, source="upload", status=DONE, progress=1.0)
        d = self.job_dir(job.id)
        d.mkdir(parents=True)
        try:
            original = d / "original_upload.mid"
            original.write_bytes(data)
            res = import_midi(original)
            midi = self.midi_path(job.id)
            write_hands_midi(res.notes, res.labels, res.ccs, midi)
            write_midi(res.notes, res.ccs, single_path_for(midi))
        except Exception:
            shutil.rmtree(d, ignore_errors=True)  # only the folder created just now
            raise
        job.note_count = len(res.notes)
        job.duration_s = round(max(n.offset for n in res.notes), 1)
        job.hand_source, job.hand_message = res.hand_source, res.message
        job.video_duration_notes = 0
        job.right_count, job.left_count = res.labels.count("R"), res.labels.count("L")
        job.finished = time.time()
        with self._lock:
            self._jobs[job.id] = job
            self._save(job)
        return job

    def retranscribe(self, job_id: str) -> Job:
        """Queue a finished job to be transcribed again from its kept audio (and video).
        Raises KeyError (no such job) or ValueError (busy, or no audio kept)."""
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                raise KeyError(job_id)
            if job.status not in (DONE, ERROR):
                raise ValueError("Job ini sedang berjalan.")
            if job.source == "upload":
                raise ValueError("File yang diunggah tidak bisa ditranskripsi ulang.")
            if self.audio_path(job_id) is None:
                raise ValueError("Audio job ini tidak disimpan (job lama); perlu diunduh ulang.")
            job.status, job.progress, job.error, job.rerun = QUEUED, 0.0, None, True
            job.queued_at = time.time()
            self._save(job)
        self._queue.put(job.id)
        return job

    def delete(self, job_id: str) -> None:
        """Delete a finished or failed job and its whole folder (MIDI files, kept audio
        and video). Raises KeyError (no such job), ValueError (running) or OSError
        (a file is in use; the job then stays in the history)."""
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                raise KeyError(job_id)
            if job.status not in (DONE, ERROR):
                raise ValueError("Job ini sedang berjalan; tunggu sampai selesai.")
            d = self.job_dir(job_id)
            if d.exists():
                shutil.rmtree(d)
            del self._jobs[job_id]

    def apply_info(self, job: Job, info: dict) -> None:
        """Store what pipeline.finish_midi reported (also for old jobs brought up to date)."""
        self._update(job, **{k: info.get(k) for k in INFO_FIELDS})

    def get(self, job_id: str) -> Job | None:
        with self._lock:
            return self._jobs.get(job_id)

    def list(self) -> list[Job]:
        with self._lock:
            return sorted(self._jobs.values(), key=lambda j: j.created, reverse=True)

    def queue_position(self, job_id: str) -> int:
        """How many queued jobs were submitted before this one (0 = next)."""
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or job.status != QUEUED:
                return 0
            return sum(
                1
                for j in self._jobs.values()
                if j.status in ACTIVE and (j.queued_at or j.created) < (job.queued_at or job.created)
            )

    # ---- worker ------------------------------------------------------------

    def _update(self, job: Job, **changes) -> None:
        with self._lock:
            for k, v in changes.items():
                setattr(job, k, v)
            self._save(job)

    def _run(self) -> None:
        while True:
            job_id = self._queue.get()
            if job_id is None:
                return
            job = self.get(job_id)
            if job is not None:
                self._process(job)

    def _progress(self, job: Job) -> Callable[[float], None]:
        return lambda p: self._update(job, progress=round(p, 3))

    def _fetch_video(self, job: Job) -> tuple[Path | None, str | None]:
        """Download the video for the hands and durations. Never fatal: returns
        (None, reason) when the job skips the video, there is no video downloader or the
        download fails."""
        if not job.use_video:
            return None, NO_VIDEO_MESSAGE
        if self._download_video is None:
            return None, None
        self._update(job, status=READING_VIDEO, progress=0.0)
        try:
            return self._download_video(job.url, self.job_dir(job.id), progress=self._progress(job)), None
        except Exception as e:  # noqa: BLE001 - the video is a bonus; rules decide without it
            traceback.print_exc()
            return None, f"Video tidak bisa diunduh ({str(e) or type(e).__name__}); dipakai aturan."

    def _finish_stage(self, job: Job, sound: Path, midi: Path, video: Path | None, video_error: str | None) -> dict:
        if video is not None:
            self._update(job, status=READING_VIDEO, progress=0.0)
        info = self._finish_fn(sound, midi, video, job.start_s)
        if video_error:
            info["hand_message"] = video_error
        return info

    def _process(self, job: Job) -> None:
        if job.rerun:
            self._rerun(job)
            return
        d = self.job_dir(job.id)
        try:
            self._update(job, status=DOWNLOADING, progress=0.0)
            res = self._download(
                job.url, d, progress=self._progress(job), start_s=job.start_s, end_s=job.end_s
            )
            self._update(
                job, title=res.title, duration_s=res.duration_s, status=TRANSCRIBING, progress=0.0
            )
            midi = self.midi_path(job.id)
            info = self._transcribe(res.wav_path, sound_path_for(midi))
            keep_audio(res.wav_path)
            video, video_error = self._fetch_video(job)
            finished = self._finish_stage(job, sound_path_for(midi), midi, video, video_error)
            self.apply_info(job, finished)
            note_count = finished.get("note_count", info.get("note_count"))  # without ghost notes
            self._update(job, status=DONE, progress=1.0, note_count=note_count, finished=time.time())
        except Exception as e:  # noqa: BLE001 - any failure becomes the job's error
            traceback.print_exc()
            self._update(job, status=ERROR, error=str(e) or type(e).__name__, finished=time.time())

    def _rerun(self, job: Job) -> None:
        """Transcribe the kept audio again (and read the kept video again), no download.
        The new files replace the old ones only when everything succeeds; on failure the
        old result stays and is still shown."""
        midi = self.midi_path(job.id)
        new = midi.with_name("result.new.mid")
        new_files = (sound_path_for(new), single_path_for(new), new)
        try:
            audio = self.audio_path(job.id)
            if audio is None:
                raise FileNotFoundError("Audio job ini tidak ada lagi.")
            self._update(job, status=TRANSCRIBING, progress=0.0)
            info = self._transcribe(audio, sound_path_for(new))
            video = self.video_path(job.id)
            if video is None:
                reason = NO_VIDEO_MESSAGE if not job.use_video else "Video tidak disimpan untuk job ini; dipakai aturan."
            else:
                reason = None
            finished = self._finish_stage(job, sound_path_for(new), new, video, reason)
            for src in new_files:  # result.new_sound.mid -> result_sound.mid, ...
                src.replace(midi.with_name(src.name.replace("result.new", "result")))
            self.apply_info(job, finished)
            self._update(
                job,
                status=DONE,
                progress=1.0,
                rerun=False,
                note_count=finished.get("note_count", info.get("note_count")),
                finished=time.time(),
            )
        except Exception as e:  # noqa: BLE001 - any failure becomes the job's error
            traceback.print_exc()
            msg = f"Transkripsi ulang gagal: {str(e) or type(e).__name__}"
            status = DONE if midi.exists() else ERROR
            self._update(job, status=status, rerun=False, error=msg, finished=time.time())
        finally:
            for f in new_files:
                f.unlink(missing_ok=True)


def keep_audio(wav: Path) -> Path:
    """Keep the downloaded audio for re-transcription, as FLAC (half the size of the
    16 kHz mono WAV, ~1 MB per minute). If it cannot be compressed, keep the WAV."""
    flac = wav.with_suffix(".flac")
    try:
        import soundfile as sf

        data, sr = sf.read(str(wav), dtype="int16")
        sf.write(str(flac), data, sr, format="FLAC")
    except Exception:  # noqa: BLE001 - not fatal: the WAV is kept instead
        flac.unlink(missing_ok=True)
        return wav
    wav.unlink(missing_ok=True)
    return flac
