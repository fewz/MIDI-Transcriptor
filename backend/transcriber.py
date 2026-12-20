"""Piano audio -> MIDI with the ByteDance piano transcription model (notes + pedal).

Writes the model output (notes as long as they sound, plus the sustain pedal) to the
given path; pipeline.py makes the files a job serves from it."""

from __future__ import annotations

import threading
import urllib.request
from pathlib import Path

MODELS_DIR = Path(__file__).resolve().parent.parent / "models"
CHECKPOINT_NAME = "note_F1=0.9677_pedal_F1=0.9186.pth"
CHECKPOINT_URL = (
    "https://zenodo.org/record/4034264/files/"
    "CRNN_note_F1%3D0.9677_pedal_F1%3D0.9186.pth?download=1"
)
CHECKPOINT_MIN_BYTES = 160_000_000  # the real file is ~165 MB; smaller means a broken download


def ensure_checkpoint(models_dir: Path = MODELS_DIR) -> Path:
    """Download the model checkpoint once. The library's own download uses wget,
    which Windows does not have, so we do it ourselves."""
    path = models_dir / CHECKPOINT_NAME
    if path.exists() and path.stat().st_size >= CHECKPOINT_MIN_BYTES:
        return path
    models_dir.mkdir(parents=True, exist_ok=True)
    part = path.with_suffix(".part")
    print(f"Mengunduh model transkripsi piano (~165 MB) ke {path} ...", flush=True)
    urllib.request.urlretrieve(CHECKPOINT_URL, part)
    if part.stat().st_size < CHECKPOINT_MIN_BYTES:
        part.unlink()
        raise RuntimeError("Unduhan model tidak lengkap; coba lagi.")
    part.replace(path)
    return path


class Transcriber:
    """Loads the model once (lazily) and reuses it; safe to call from one worker thread."""

    def __init__(self, device: str | None = None):
        self._device = device
        self._model = None
        self._lock = threading.Lock()

    @property
    def device(self) -> str:
        if self._device is None:
            import torch

            self._device = "cuda" if torch.cuda.is_available() else "cpu"
        return self._device

    def _load(self):
        if self._model is None:
            from piano_transcription_inference import PianoTranscription

            ckpt = ensure_checkpoint()
            self._model = PianoTranscription(device=self.device, checkpoint_path=str(ckpt))
        return self._model

    def __call__(self, wav_path: Path, midi_path: Path) -> dict:
        # The library's own load_audio() is broken on current librosa; our WAV is
        # already 16 kHz mono (see downloader.convert_to_wav), so read it directly.
        import soundfile as sf
        from piano_transcription_inference import sample_rate

        audio, sr = sf.read(str(wav_path), dtype="float32", always_2d=False)
        if sr != sample_rate or audio.ndim != 1:
            raise ValueError(f"Expected {sample_rate} Hz mono WAV, got {sr} Hz, shape {audio.shape}")
        with self._lock:
            model = self._load()
            result = model.transcribe(audio, str(midi_path))
        notes = result.get("est_note_events") or []
        return {"note_count": len(notes), "device": self.device}
