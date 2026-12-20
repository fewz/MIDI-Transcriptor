"""Generate small 'falling notes' piano videos for tests (no download needed)."""

from __future__ import annotations

import random
from pathlib import Path

import numpy as np

from backend.hands import LEFT, RIGHT, Note

GREEN = (80, 200, 80)  # BGR
BLUE = (230, 140, 40)
WHITE_SEMIS = {0, 2, 4, 5, 7, 9, 11}


def example_song(seconds: float = 8.0, seed: int = 3) -> tuple[list[Note], list[str]]:
    rnd = random.Random(seed)
    rows = []
    t = 0.5
    while t < seconds - 0.5:
        d = rnd.choice([0.25, 0.5])
        rows.append((t, d * 0.9, rnd.randint(62, 84), RIGHT))
        if rnd.random() < 0.7:
            rows.append((t, 0.45, rnd.randint(36, 57), LEFT))
        t += d
    rows.sort(key=lambda r: (r[0], r[2]))
    return [Note(o, o + d, p, 80) for o, d, p, _ in rows], [h for *_, h in rows]


def make_video(
    path: Path,
    notes: list[Note],
    hands: list[str],
    colours: dict[str, tuple[int, int, int]] | None = None,
    low: int = 21,
    high: int = 108,
    size: tuple[int, int] = (640, 360),
    fps: int = 30,
    video_lead_s: float = 0.0,
    falling: bool = True,
    light_keys: bool = True,
) -> None:
    """Video where key `p` lights up in its hand's colour while the note sounds.
    `video_lead_s`: the video shows everything this much later than the note times."""
    import cv2

    colours = colours or {RIGHT: GREEN, LEFT: BLUE}
    w, h = size
    kb_top, kb_bottom = int(h * 0.72), int(h * 0.95)
    black_bottom = kb_top + int((kb_bottom - kb_top) * 0.6)
    whites = [p for p in range(low, high + 1) if p % 12 in WHITE_SEMIS]
    ww = w / len(whites)
    x_of: dict[int, tuple[float, float, bool]] = {}
    for i, p in enumerate(whites):
        x_of[p] = (i * ww, (i + 1) * ww, False)
        if (p + 1) % 12 not in WHITE_SEMIS and p + 1 <= high:
            cx = (i + 1) * ww
            x_of[p + 1] = (cx - 0.3 * ww, cx + 0.3 * ww, True)

    duration = max(n.offset for n in notes) + video_lead_s + 0.5
    speed = h * 0.35  # px per second of the falling notes
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), fps, size)
    for f in range(int(duration * fps)):
        t = f / fps - video_lead_s
        img = np.full((h, w, 3), 30, np.uint8)
        down = {n.pitch: hands[j] for j, n in enumerate(notes) if n.onset <= t < n.offset} if light_keys else {}
        if falling:
            for j, n in enumerate(notes):
                if n.pitch not in x_of:
                    continue
                y_bottom = kb_top - (n.onset - t) * speed
                y_top = y_bottom - (n.offset - n.onset) * speed
                y0, y1 = max(0, int(y_top)), min(kb_top, int(y_bottom))
                if y1 > y0:
                    x0, x1, _ = x_of[n.pitch]
                    cv2.rectangle(img, (int(x0) + 1, y0), (int(x1) - 1, y1), colours[hands[j]], -1)
        for p in whites:
            x0, x1, _ = x_of[p]
            c = colours[down[p]] if p in down else (235, 235, 235)
            cv2.rectangle(img, (int(x0), kb_top), (int(x1) - 1, kb_bottom), c, -1)
            cv2.line(img, (int(x0), kb_top), (int(x0), kb_bottom), (60, 60, 60), 1)
        for p, (x0, x1, black) in x_of.items():
            if black:
                c = tuple(int(v * 0.6) for v in colours[down[p]]) if p in down else (20, 20, 20)
                cv2.rectangle(img, (int(x0), kb_top), (int(x1), black_bottom), c, -1)
        writer.write(img)
    writer.release()


def noise_video(path: Path, seconds: float = 3.0, size=(640, 360), fps: int = 30) -> None:
    import cv2

    rnd = np.random.default_rng(0)
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"mp4v"), fps, size)
    for _ in range(int(seconds * fps)):
        writer.write(rnd.integers(0, 255, (size[1], size[0], 3), dtype=np.uint8))
    writer.release()
