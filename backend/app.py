"""FastAPI app: job API plus the static frontend page."""

from __future__ import annotations

import logging
import threading
from contextlib import asynccontextmanager
from dataclasses import asdict
from pathlib import Path
from typing import Literal
from urllib.parse import unquote

from fastapi import FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, model_validator

from .downloader import DownloadError, download_audio, download_video, validate_url
from .editing import (
    HIGHEST,
    LOWEST,
    MAX_NOTES,
    MAX_UPLOAD_BYTES,
    VersionNameError,
    find_version,
    json_to_notes,
    json_to_pedal,
    list_versions,
    notes_to_json,
    pedal_to_json,
    read_hands_midi,
    save_version,
)
from .hands import Note
from .jobs import DONE, ERROR, Job, JobManager
from .keypress import sound_path_for
from .pipeline import ensure_finished, single_path_for
from .simplify import DEFAULT_KEEP, DEFAULT_MIN_NOTES, simplify

log = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
FRONTEND_DIR = ROOT / "frontend"


class JobRequest(BaseModel):
    url: str
    start_s: float | None = Field(default=None, ge=0)
    end_s: float | None = Field(default=None, gt=0)
    use_video: bool = True


class NoteIn(BaseModel):
    pitch: int = Field(ge=LOWEST, le=HIGHEST)
    start: float = Field(ge=0)
    end: float
    velocity: int = Field(ge=1, le=127)
    hand: Literal["R", "L"]

    @model_validator(mode="after")
    def end_after_start(self) -> NoteIn:
        if self.end <= self.start:
            raise ValueError("end harus setelah start")
        return self


class PedalIn(BaseModel):
    time: float = Field(ge=0)
    control: int = Field(ge=0, le=127)
    value: int = Field(ge=0, le=127)


class SimplifyRequest(BaseModel):
    notes: list[NoteIn] = Field(max_length=MAX_NOTES)
    min_notes: int = Field(default=DEFAULT_MIN_NOTES, ge=2, le=10)
    keep: int = Field(default=DEFAULT_KEEP, ge=1, le=9)

    @model_validator(mode="after")
    def keep_below_min(self) -> SimplifyRequest:
        if self.keep >= self.min_notes:
            raise ValueError("Jumlah not yang disisakan harus lebih kecil dari ukuran akord.")
        return self


class SaveVersionRequest(BaseModel):
    name: str
    notes: list[NoteIn] = Field(max_length=MAX_NOTES)
    pedal: list[PedalIn] = Field(default_factory=list, max_length=100_000)
    overwrite: bool = False


def job_view(manager: JobManager, job: Job) -> dict:
    d = asdict(job)
    d["queue_position"] = manager.queue_position(job.id)
    d["midi_url"] = f"/api/jobs/{job.id}/midi" if job.status == DONE else None
    d["download_name"] = job.download_name
    d["can_retranscribe"] = (
        job.source != "upload" and job.status in (DONE, ERROR) and manager.audio_path(job.id) is not None
    )
    d["versions"] = list_versions(manager.versions_dir(job.id)) if job.status == DONE else []
    return d


def create_app(manager: JobManager | None = None) -> FastAPI:
    if manager is None:
        from .transcriber import Transcriber

        manager = JobManager(
            DATA_DIR, download=download_audio, transcribe=Transcriber(), download_video=download_video
        )
    upgrade_lock = threading.Lock()  # the page asks for 3 files at once; convert old jobs once

    def bring_up_to_date(job: Job) -> None:
        """Convert a job made by an older version, once. Uploads are never converted: they have
        no model output, and ensure_finished would take result.mid for it."""
        if job.source == "upload":
            return
        with upgrade_lock:
            try:
                info = ensure_finished(manager.midi_path(job.id), job.start_s)
                if info is not None:
                    manager.apply_info(job, info)
            except Exception:  # an unreadable old file is still served as it is
                log.exception("bringing job %s up to date failed", job.id)

    def done_job(job_id: str) -> Job:
        job = manager.get(job_id)
        if job is None:
            raise HTTPException(404, "Job tidak ditemukan.")
        if job.status != DONE or not manager.midi_path(job_id).exists():
            raise HTTPException(409, "Transkripsi belum selesai.")
        return job

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        manager.start()
        yield
        manager.stop()

    app = FastAPI(title="MIDITranscriptor", lifespan=lifespan)
    app.state.manager = manager

    @app.middleware("http")
    async def no_cache(request, call_next):
        # Always revalidate the page and API, so an updated app.js is never stale.
        response = await call_next(request)
        response.headers.setdefault("Cache-Control", "no-cache")
        return response

    @app.get("/health")
    def health() -> dict:
        return {"ok": True}

    @app.post("/api/jobs", status_code=201)
    def create_job(req: JobRequest) -> dict:
        try:
            url = validate_url(req.url)
        except DownloadError as e:
            raise HTTPException(400, str(e)) from e
        if req.start_s and req.end_s and req.end_s <= req.start_s:
            raise HTTPException(400, "Waktu selesai harus setelah waktu mulai.")
        return job_view(manager, manager.submit(url, req.start_s, req.end_s, req.use_video))

    @app.get("/api/jobs")
    def list_jobs() -> list[dict]:
        return [job_view(manager, j) for j in manager.list()]

    @app.get("/api/jobs/{job_id}")
    def get_job(job_id: str) -> dict:
        job = manager.get(job_id)
        if job is None:
            raise HTTPException(404, "Job tidak ditemukan.")
        return job_view(manager, job)

    @app.post("/api/jobs/{job_id}/retranscribe")
    def retranscribe(job_id: str) -> dict:
        """Transcribe a job again from its kept audio (no download)."""
        try:
            return job_view(manager, manager.retranscribe(job_id))
        except KeyError as e:
            raise HTTPException(404, "Job tidak ditemukan.") from e
        except ValueError as e:
            raise HTTPException(409, str(e)) from e

    @app.delete("/api/jobs/{job_id}", status_code=204)
    def delete_job(job_id: str) -> None:
        """Remove a job from the history, with its MIDI files, audio and video."""
        try:
            with upgrade_lock:  # not while an old job's files are being converted
                manager.delete(job_id)
        except KeyError as e:
            raise HTTPException(404, "Job tidak ditemukan.") from e
        except ValueError as e:
            raise HTTPException(409, str(e)) from e
        except OSError as e:
            log.exception("deleting job %s failed", job_id)
            raise HTTPException(409, f"File job ini sedang dipakai, coba lagi: {e}") from e

    @app.get("/api/jobs/{job_id}/midi")
    def get_midi(
        job_id: str, download: bool = False, variant: Literal["keys", "single", "sound"] = "keys"
    ) -> FileResponse:
        """variant=keys: 2 hand tracks, key-press durations + pedal (default);
        single: the same notes in 1 track; sound: the model output, notes as long as they
        sound (see backend/pipeline.py)."""
        job = manager.get(job_id)
        path = manager.midi_path(job_id)
        if job is None or job.status != DONE or not path.exists():
            raise HTTPException(404, "MIDI belum tersedia.")
        bring_up_to_date(job)
        name = job.download_name.removesuffix(".mid")
        other = {"sound": (sound_path_for(path), " (asli)"), "single": (single_path_for(path), " (1 track)")}
        if variant in other and other[variant][0].exists():
            path, suffix = other[variant]
            name += suffix
        name += ".mid"
        return FileResponse(path, media_type="audio/midi", filename=name if download else None)

    # ---- editor -----------------------------------------------------------

    @app.get("/api/jobs/{job_id}/notes")
    def get_notes(job_id: str, version: str | None = None) -> dict:
        """Notes and pedal as JSON: of a saved version, or of the original (result.mid)."""
        job = done_job(job_id)
        if version is None:
            bring_up_to_date(job)
            path = manager.midi_path(job_id)
        else:
            path = find_version(manager.versions_dir(job_id), version)
            if path is None:
                raise HTTPException(404, f'Versi "{version}" tidak ditemukan.')
        try:
            notes, labels, ccs = read_hands_midi(path)
        except Exception as e:
            log.exception("reading %s failed", path)
            raise HTTPException(500, "File MIDI tidak bisa dibaca.") from e
        return {
            "title": job.title or job.url,
            "source": job.source,
            "version": path.stem if version is not None else None,
            "notes": notes_to_json(notes, labels),
            "pedal": pedal_to_json(ccs),
        }

    @app.get("/api/jobs/{job_id}/versions")
    def get_versions(job_id: str) -> list[dict]:
        done_job(job_id)
        return list_versions(manager.versions_dir(job_id))

    @app.post("/api/jobs/{job_id}/versions", status_code=201)
    def post_version(job_id: str, req: SaveVersionRequest) -> dict:
        """Save the edited notes as versions/<name>.mid. Never writes result.mid; an existing name
        is refused (409) unless overwrite=true, which only replaces an earlier version."""
        done_job(job_id)
        notes, labels = json_to_notes([n.model_dump() for n in req.notes])
        if not notes:
            raise HTTPException(400, "Tidak ada not untuk disimpan.")
        ccs = json_to_pedal([p.model_dump() for p in req.pedal])
        try:
            return save_version(manager.versions_dir(job_id), req.name, notes, labels, ccs, req.overwrite)
        except VersionNameError as e:
            raise HTTPException(400, str(e)) from e
        except FileExistsError as e:
            raise HTTPException(409, f'Nama "{req.name.strip()}" sudah dipakai. Pilih nama lain.') from e
        except FileNotFoundError as e:
            raise HTTPException(404, f'Versi "{req.name.strip()}" tidak ditemukan.') from e

    @app.get("/api/jobs/{job_id}/versions/{name}/midi")
    def get_version_midi(job_id: str, name: str, download: bool = False) -> FileResponse:
        job = done_job(job_id)
        path = find_version(manager.versions_dir(job_id), name)
        if path is None:
            raise HTTPException(404, f'Versi "{name}" tidak ditemukan.')
        filename = f"{job.download_name.removesuffix('.mid')} - {path.stem}.mid"
        return FileResponse(path, media_type="audio/midi", filename=filename if download else None)

    @app.post("/api/simplify")
    def post_simplify(req: SimplifyRequest) -> dict:
        """Which of the given notes stay when thick chords are simplified (per hand).
        Indices into req.notes, in the order sent; nothing is written."""
        notes = [Note(n.start, n.end, n.pitch, n.velocity) for n in req.notes]
        keep = simplify(notes, [n.hand for n in req.notes], req.min_notes, req.keep)
        return {"keep": keep, "removed": len(notes) - len(keep)}

    @app.post("/api/uploads", status_code=201)
    async def upload_midi(request: Request) -> dict:
        """A .mid as the raw request body (no python-multipart needed), file name in the
        X-Filename header (percent-encoded), at most 5 MB. Becomes a finished job."""
        too_big = HTTPException(413, "File terlalu besar (maks. 5 MB).")
        declared = request.headers.get("content-length")
        if declared and declared.isdigit() and int(declared) > MAX_UPLOAD_BYTES:
            raise too_big
        chunks, size = [], 0
        async for chunk in request.stream():
            size += len(chunk)
            if size > MAX_UPLOAD_BYTES:
                raise too_big
            chunks.append(chunk)
        data = b"".join(chunks)
        if not data:
            raise HTTPException(400, "File kosong.")
        filename = unquote(request.headers.get("x-filename", "")) or "Upload MIDI"
        try:
            job = await run_in_threadpool(manager.add_upload, filename, data)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        return job_view(manager, job)

    if FRONTEND_DIR.exists():
        app.mount("/", StaticFiles(directory=FRONTEND_DIR, html=True), name="frontend")
    return app


app = create_app()
