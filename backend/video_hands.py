"""Read which hand plays each note from a 'falling notes' piano video.

All work is done on frames scaled to at most 640 px wide.
1. Median frame of ~120 sampled frames: moving notes, particles and hands mostly vanish.
2. Keyboard in the picture (if any): bright white-key rows with a row of black keys above;
   the 2-and-3 grouping of the black keys gives note names, a line (or a slight curve,
   for a filmed piano) gives every key's x position.
3. Hit line: the lowest row where coloured falling notes appear.
4. Read every frame once: the whole hit line, and every key of the keyboard.
5. Two ways to find each audio note in the picture; the one matching more notes wins:
   - falling notes: events "a note reaches the hit line at (time, x)"; the pitch -> x
     line and the audio/video offset are learned from the data (RANSAC), because the
     notes are drawn by a program and need not line up with a filmed keyboard;
   - lit keys: the keyboard's own keys light up; offset and octave are searched.
   Matches are counted above chance (the same mapping at surely wrong offsets).
6. Colour of every note, two-means on the hue circle: two clear clusters mean the video
   colours the hands; the cluster with the higher notes is the right hand.
7. Key-press duration of every note: how long its key stays lit / its bar keeps crossing
   the hit line (the bars are drawn from the original MIDI, so that is how long the key
   was held, which the audio cannot tell under the pedal).
Anything that does not fit returns no hints and no durations, and the rules decide.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from .hands import LEFT, RIGHT, Hint, Note

MAX_WIDTH = 640
MEDIAN_SAMPLES = 120
WHITE_NAMES = [0, 2, 4, 5, 7, 9, 11]  # semitone of each white key in an octave (C D E F G A B)
BLACK_BOUNDARY = {1: 1, 2: 3, 4: 6, 5: 8, 6: 10}  # boundary index mod 7 -> semitone of the black key

# Status values
COLORS = "colors"  # hands read from the video
NO_COLORS = "no_colors"  # keyboard found, but no two hand colours
NO_KEYBOARD = "no_keyboard"  # no keyboard found in the picture
NO_MATCH = "no_match"  # keyboard found, but its keys do not light up with the audio's notes


@dataclass
class Keyboard:
    top: int  # first row of the keys
    white_top: int  # first row below the black keys
    bottom: int  # last row of the keys
    poly: tuple[float, ...]  # x = polyval(poly, boundary index); degree 1, or 2 for lens distortion
    first_white: int  # lowest visible white index (relative: index 0 is a C)
    last_white: int
    hit_y: int | None = None  # row where falling notes end (often a gap above the keys)

    def x(self, boundary: float) -> float:
        return float(np.polyval(self.poly, boundary))

    def keys(self, octave: int = 0, clip: bool = True) -> list[tuple[int, float, bool]]:
        """(midi pitch, x, is_black) of every visible key, if relative octave 0 is `octave`.
        With clip=False, pitches outside the piano range are kept (relative use)."""
        out = []
        for i in range(self.first_white, self.last_white + 1):
            pitch = 12 * (math.floor(i / 7) + octave) + WHITE_NAMES[i % 7]
            out.append((pitch, self.x(i + 0.5), False))
            b = (i + 1) % 7  # black key on the boundary to the right of white key i
            if b in BLACK_BOUNDARY and i + 1 <= self.last_white:
                out.append((pitch + 1, self.x(i + 1), True))
        return [k for k in out if 21 <= k[0] <= 108] if clip else out


@dataclass
class VideoHandsResult:
    status: str
    hints: dict[int, Hint] = field(default_factory=dict)
    details: dict = field(default_factory=dict)
    # note index -> (key-press duration in seconds, confidence 0..1); only notes found
    durations: dict[int, tuple[float, float]] = field(default_factory=dict)

    @property
    def message(self) -> str:
        return {
            COLORS: "Tangan dibaca dari warna video.",
            NO_COLORS: "Video tidak membedakan warna tangan; dipakai aturan.",
            NO_KEYBOARD: "Keyboard tidak ditemukan di video; dipakai aturan.",
            NO_MATCH: "Tuts di video tidak cocok dengan audio; dipakai aturan.",
        }.get(self.status, self.status)


# ---- frames -----------------------------------------------------------------


def _open(path: Path):
    import cv2

    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        raise RuntimeError(f"Video tidak bisa dibuka: {path}")
    return cap


def _resize(frame: np.ndarray) -> np.ndarray:
    import cv2

    h, w = frame.shape[:2]
    if w <= MAX_WIDTH:
        return frame
    return cv2.resize(frame, (MAX_WIDTH, round(h * MAX_WIDTH / w)), interpolation=cv2.INTER_AREA)


def median_frame(path: Path, samples: int = MEDIAN_SAMPLES) -> np.ndarray:
    import cv2

    cap = _open(path)
    n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT)) or 0
    frames = []
    idx = np.linspace(0, max(n - 1, 0), num=min(samples, max(n, 1))).astype(int)
    for i in idx:
        cap.set(cv2.CAP_PROP_POS_FRAMES, int(i))
        ok, frame = cap.read()
        if ok:
            frames.append(_resize(frame))
    cap.release()
    if not frames:
        raise RuntimeError("Video tidak punya frame yang bisa dibaca.")
    return np.median(np.stack(frames), axis=0).astype(np.uint8)


# ---- keyboard detection ---------------------------------------------------------


def _runs(mask: np.ndarray) -> list[tuple[int, int]]:
    """(start, end_exclusive) of every run of True in a 1-D mask."""
    padded = np.concatenate([[False], mask, [False]])
    d = np.diff(padded.astype(np.int8))
    return list(zip(np.flatnonzero(d == 1), np.flatnonzero(d == -1), strict=True))


def _black_keys_in_row(row: np.ndarray, white_level: float) -> list[float]:
    """Centers of dark runs that look like black keys in one grey row."""
    dark = row < min(90, white_level * 0.45)
    # runs touching the frame edge are background or a key cut in half: skip them
    runs = [(s, e) for s, e in _runs(dark) if e - s >= 2 and s > 0 and e < len(row)]
    if len(runs) < 8:
        return []
    widths = np.array([e - s for s, e in runs])
    mw = np.median(widths)
    return [(s + e - 1) / 2 for s, e in runs if 0.5 * mw <= e - s <= 1.8 * mw]


def fit_black_keys(centers: np.ndarray) -> tuple[np.ndarray, float] | None:
    """Find a polynomial x = polyval(poly, boundary_index) for the black keys,
    where boundary index b means 'between white keys b-1 and b' and index 0 is a C.

    Tries a range of white-key widths (the gaps between black keys, in white keys, must be
    whole numbers: real pianos are only roughly regular, and a key hidden by a hand makes
    a gap of 3) and all 7 positions in the octave; keeps the combination where every black
    key falls on a C# D# F# G# A# position and the line fits best. A camera filming a real
    piano bends the keyboard slightly (keys at the sides look narrower), so a quadratic is
    tried as well when there are enough keys. Returns (poly, residual in white keys)."""
    gaps = np.diff(centers)
    if len(gaps) < 7 or gaps.min() <= 0:
        return None
    s = float(np.percentile(gaps, 30))
    best = None
    for u in np.linspace(0.55 * s, 1.15 * s, 61):
        r = gaps / u
        steps = np.maximum(1, np.round(r))
        if np.abs(r - steps).max() > 0.42 or steps.max() > 4:
            continue
        b = np.concatenate([[0], np.cumsum(steps)]).astype(int)
        for phase in range(7):
            ba = b + phase
            if any((x % 7) not in BLACK_BOUNDARY for x in ba):
                continue
            for deg in (1, 2) if len(ba) >= 12 else (1,):
                poly = np.polyfit(ba, centers, deg)
                slope = np.polyval(np.polyder(poly), ba)
                if slope.min() <= 2:
                    continue
                resid = float((np.abs(np.polyval(poly, ba) - centers) / slope).max())
                if resid < 0.35 and (best is None or resid < best[0]):
                    best = (resid, poly)
    return None if best is None else (best[1], best[0])


def detect_keyboard(frame: np.ndarray) -> Keyboard | None:
    import cv2

    gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY).astype(np.float32)
    h = gray.shape[0]
    bright_frac = (gray > 140).mean(axis=1)

    # White-only zone: the longest run of mostly-bright rows in the lower 75 % of the frame.
    rows = bright_frac > 0.75
    rows[: int(h * 0.25)] = False
    runs = [r for r in _runs(rows) if r[1] - r[0] >= max(3, h * 0.015)]
    if not runs:
        return None
    white_top, bottom = max(runs, key=lambda r: r[1] - r[0])
    bottom -= 1
    white_level = float(np.median(gray[white_top : bottom + 1]))

    # Black-key zone: rows above the white zone that still show many black keys.
    top = white_top
    zone_rows: list[tuple[int, list[float]]] = []
    y = white_top - 1
    while y >= 0:
        keys = _black_keys_in_row(gray[y], white_level)
        if len(keys) < 8:
            break
        zone_rows.append((y, keys))
        top = y
        y -= 1
    if white_top - top < 3:
        return None

    # Fit on several rows around the middle of the black keys (a hand or a shadow can
    # split or hide a key in one row); keep the cleanest fit.
    mid = top + 0.45 * (white_top - top)
    best = None
    for _, keys in sorted(zone_rows, key=lambda r: abs(r[0] - mid))[:15]:
        keys = np.array(keys)
        # an odd dark spot at either end (a shadow, the case of the piano) breaks the
        # pattern: retry without the outermost key on each side
        for sub in (keys, keys[1:], keys[:-1], keys[1:-1]):
            fit = fit_black_keys(sub)
            if fit is not None:
                if best is None or fit[1] < best[1]:
                    best = fit
                break
    if best is None:
        return None
    poly = best[0]

    # Horizontal extent from the white zone
    white_row = gray[(white_top + bottom) // 2] > white_level * 0.6
    xs = np.flatnonzero(white_row)
    if len(xs) == 0:
        return None
    lo, hi = xs.min(), xs.max() + 1
    tol = 0.25 * float(np.polyval(np.polyder(poly), 0)) if len(poly) > 1 else 1.0  # a quarter key
    idx = [i for i in range(-80, 200) if np.polyval(poly, i) >= lo - tol and np.polyval(poly, i + 1) <= hi + tol]
    if len(idx) < 10:
        return None
    first, last = idx[0], idx[-1]
    return Keyboard(int(top), int(white_top), int(bottom), tuple(float(c) for c in poly), first, last)


# ---- reading the video ------------------------------------------------------------


def find_hit_line(path: Path, kb: Keyboard | None, samples: int = 80) -> int | None:
    """The lowest row where coloured falling notes appear (above the keyboard if known).

    Many videos stop the falling notes a little above the keys (a dark gap), so the place
    to read a note's colour is that line, not the row just above the keys."""
    import cv2

    cap = _open(path)
    n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT)) or 0
    y0 = acc = None
    for i in np.linspace(0, max(n - 1, 0), num=min(samples, max(n, 1))).astype(int):
        cap.set(cv2.CAP_PROP_POS_FRAMES, int(i))
        ok, frame = cap.read()
        if not ok:
            continue
        frame = _resize(frame)
        h = frame.shape[0]
        if kb is not None:
            # stop 3 rows above the keys: the keyboard's edge (felt, a bar) is not a note
            y_end = kb.top - 3
            y0 = max(0, y_end - round(0.35 * h))
        else:
            y0, y_end = round(0.1 * h), round(0.97 * h)
        hsv = cv2.cvtColor(frame[y0:y_end], cv2.COLOR_BGR2HSV)
        colourful = ((hsv[..., 1] > 70) & (hsv[..., 2] > 60)).mean(axis=1)
        acc = colourful if acc is None else acc + colourful
    cap.release()
    if acc is None or acc.max() <= 0:
        return None
    level = float(np.median(acc[: max(1, len(acc) // 2)]))  # typical note density higher up
    if level <= 0:
        return None
    rows = np.flatnonzero(acc > 0.6 * level)
    # a few rows up, inside the notes rather than on their soft bottom edge
    return int(y0 + rows.max() - 6) if len(rows) else None


@dataclass
class KeyChannel:
    """The keys themselves (they light up in many videos), per frame and key column."""

    pitches: np.ndarray  # (K,) midi pitch per key column, relative (octave 0)
    is_black: np.ndarray  # (K,)
    pressed: np.ndarray  # (F, K) bool
    hue: np.ndarray  # (F, K) degrees 0..360, nan where not pressed


@dataclass
class VideoSamples:
    fps: float
    width: int
    line: np.ndarray | None  # (F, W) bool: coloured at the hit line (falling notes)
    line_hue: np.ndarray | None  # (F, W) uint8: hue in degrees / 2
    keys: KeyChannel | None


def _is_coloured(sample: np.ndarray, base: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(coloured mask, hue 0..179) of a row of BGR samples compared with their idle colour."""
    import cv2

    hsv = cv2.cvtColor(sample.reshape(1, -1, 3).astype(np.uint8), cv2.COLOR_BGR2HSV)[0]
    changed = np.linalg.norm(sample.astype(np.float32) - base.astype(np.float32), axis=1) > 45
    return changed & (hsv[:, 1] > 70) & (hsv[:, 2] > 60), hsv[:, 0]


def read_video(path: Path, median: np.ndarray, hit_y: int | None, kb: Keyboard | None) -> VideoSamples:
    """Read every frame once: the whole hit line (falling notes), and every key (lit keys)."""
    import cv2

    h, w = median.shape[:2]
    base_line = None
    if hit_y is not None:
        band = slice(max(0, hit_y - 1), min(h, hit_y + 2))
        base_line = median[band].mean(axis=0)
    if kb is not None:
        keys = kb.keys(clip=False)
        kx = np.clip(np.array([round(x) for _, x, _ in keys]), 1, w - 2)
        black = np.array([b for *_, b in keys])
        ky = np.where(
            black,
            kb.top + round(0.55 * (kb.white_top - kb.top)),
            kb.white_top + round(0.5 * (kb.bottom - kb.white_top)),
        )

        def patch(img: np.ndarray) -> np.ndarray:  # (K, 3) mean of 3x3 patches
            acc = np.zeros((len(kx), 3), np.float32)
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    acc += img[np.clip(ky + dy, 0, h - 1), kx + dx]
            return acc / 9

        base_keys = patch(median)

    cap = _open(path)
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    line, line_hue, key_p, key_h = [], [], [], []
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        frame = _resize(frame)
        if frame.shape[:2] != (h, w):
            continue
        if base_line is not None:
            m, hue = _is_coloured(frame[band].mean(axis=0), base_line)
            line.append(m)
            line_hue.append(hue)
        if kb is not None:
            m, hue = _is_coloured(patch(frame), base_keys)
            key_p.append(m)
            key_h.append(np.where(m, hue.astype(np.float32) * 2.0, np.nan))
    cap.release()
    if not line and not key_p:
        raise RuntimeError("Video tidak punya frame yang bisa dibaca.")
    key_channel = None
    if kb is not None:
        keys = kb.keys(clip=False)
        key_channel = KeyChannel(
            np.array([p for p, _, _ in keys]),
            np.array([b for *_, b in keys]),
            np.array(key_p),
            np.array(key_h, dtype=np.float32),
        )
    return VideoSamples(
        float(fps),
        w,
        np.array(line) if line else None,
        np.array(line_hue) if line_hue else None,
        key_channel,
    )


# ---- falling notes: learn where each pitch lands ------------------------------------

# Position of each semitone on a keyboard, in white keys from the octave's C (key centres).
KEY_POS = [0.5, 1.0, 1.5, 2.0, 2.5, 3.5, 4.0, 4.5, 5.0, 5.5, 6.0, 6.5]
BLACK_SEMITONES = {1, 3, 6, 8, 10}


def key_pos(pitch: int) -> float:
    return 7 * (pitch // 12) + KEY_POS[pitch % 12]


def line_events(s: VideoSamples) -> tuple[np.ndarray, np.ndarray]:
    """(time, x) of every falling note arriving at the hit line."""
    ts, xs = [], []
    prev = np.zeros(s.width, bool)
    for f, m in enumerate(s.line):
        for a, b in _runs(m):
            if b - a >= 2 and not prev[a:b].any():
                ts.append(f / s.fps)
                xs.append((a + b - 1) / 2)
        prev = m
    return np.array(ts), np.array(xs)


def fit_line_mapping(
    notes: list[Note], ev_t: np.ndarray, ev_x: np.ndarray, fps: float, width: int,
    start_s: float = 0.0, max_shift_s: float = 3.0, seed: int = 0,
) -> tuple[float, float, float, float] | None:
    """Learn x = a * key_pos(pitch) + b and the audio->video offset dt from the data:
    the falling notes are drawn by a program, not filmed, so they need not line up with
    a filmed keyboard below them. Returns (dt, a, b, fraction of notes matched)."""
    if len(ev_t) < 10 or len(notes) < 10:
        return None
    on = np.array([n.onset for n in notes])
    u = np.array([key_pos(n.pitch) for n in notes])
    res = 1.0 / fps

    # 1. candidate offsets from the timing alone (onset counts per frame, cross-correlated)
    n_bins = int((max(ev_t.max(), on.max() + start_s) + max_shift_s + 1) / res) + 1
    a_cnt = np.bincount(np.clip(((on + start_s) / res).astype(int), 0, n_bins - 1), minlength=n_bins)
    v_cnt = np.bincount(np.clip((ev_t / res).astype(int), 0, n_bins - 1), minlength=n_bins)
    k = np.array([1.0, 2.0, 1.0])
    a_s, v_s = np.convolve(a_cnt, k, "same"), np.convolve(v_cnt, k, "same")
    max_lag = int(max_shift_s / res)
    corr = []
    for lag in range(-max_lag, max_lag + 1):
        if lag >= 0:
            corr.append(float(np.dot(a_s[: n_bins - lag], v_s[lag:])))
        else:
            corr.append(float(np.dot(a_s[-lag:], v_s[: n_bins + lag])))
    order = np.argsort(corr)[::-1]
    lags: list[int] = []
    for i in order:
        lag = int(i) - max_lag
        if all(abs(lag - other) > 3 for other in lags):
            lags.append(lag)
        if len(lags) == 6:
            break

    # 2. for each offset: pair notes with events arriving at about the same time, and find
    #    the line through the most pairs (RANSAC)
    rng = np.random.default_rng(seed)
    order_t = np.argsort(ev_t)
    ev_t, ev_x = ev_t[order_t], ev_x[order_t]
    best = None
    for lag in lags:
        dt = start_s + lag * res
        lo = np.searchsorted(ev_t, on + dt - 2.5 * res)
        hi = np.searchsorted(ev_t, on + dt + 2.5 * res)
        pj = np.concatenate([np.full(h - lo_, j) for j, (lo_, h) in enumerate(zip(lo, hi, strict=True))]).astype(int)
        pe = np.concatenate([np.arange(lo_, h) for lo_, h in zip(lo, hi, strict=True)]).astype(int)
        if len(pj) < 10:
            continue
        pu, px = u[pj], ev_x[pe]
        a_min, a_max = width / 80, width / 10
        for _ in range(400):
            i1, i2 = rng.integers(0, len(pj), 2)
            du = pu[i2] - pu[i1]
            if abs(du) < 3:
                continue
            a = (px[i2] - px[i1]) / du
            if not a_min <= a <= a_max:
                continue
            b = px[i1] - a * pu[i1]
            inl = np.abs(px - (a * pu + b)) < 0.35 * a
            score = len(np.unique(pj[inl])) / len(notes)
            if best is None or score > best[0]:
                best = (score, a, b, pj[inl], pe[inl])
    if best is None:
        return None
    score, a, b, ij, ie = best
    # refine the line and the offset on the inliers
    a, b = np.polyfit(u[ij], ev_x[ie], 1)
    dt = float(np.median(ev_t[ie] - on[ij]))

    # Chance level: with notes everywhere (noise, sparkles) some pairs always line up.
    # Count the matches the same line gets at offsets that are surely wrong, and keep
    # only what is above that.
    def matched(d: float) -> float:
        lo = np.searchsorted(ev_t, on + d - 2.5 * res)
        hi = np.searchsorted(ev_t, on + d + 2.5 * res)
        hit = 0
        for j, (lo_, h) in enumerate(zip(lo, hi, strict=True)):
            if h > lo_ and np.any(np.abs(ev_x[lo_:h] - (a * u[j] + b)) < 0.35 * a):
                hit += 1
        return hit / len(notes)

    chance = max(matched(dt + d) for d in (-2.3, -1.7, 1.7, 2.3))
    return dt, float(a), float(b), float(matched(dt) - chance)


def note_colours_line(
    notes: list[Note], s: VideoSamples, dt: float, a: float, b: float
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Per note: circular-mean hue (degrees, nan if none), confidence 0..1, is_black."""
    n_frames = s.line.shape[0]
    hues = np.full(len(notes), np.nan)
    conf = np.zeros(len(notes))
    black = np.array([n.pitch % 12 in BLACK_SEMITONES for n in notes])
    for j, n in enumerate(notes):
        x = round(a * key_pos(n.pitch) + b)
        if not 1 <= x <= s.width - 2:
            continue
        f0 = max(0, round((n.onset + dt + 0.02) * s.fps))
        f1 = min(n_frames, round((n.onset + dt + min(max(n.offset - n.onset, 0.05), 0.25)) * s.fps) + 1)
        if f0 >= f1:
            continue
        m = s.line[f0:f1, x - 1 : x + 2]
        hit = m.any(axis=1)
        if not hit.any():
            continue
        hh = np.radians(s.line_hue[f0:f1, x - 1 : x + 2][m].astype(np.float32) * 2.0)
        hues[j] = math.degrees(math.atan2(np.sin(hh).mean(), np.cos(hh).mean())) % 360
        conf[j] = hit.mean()
    return hues, conf, black


# ---- lit keys: the keyboard found in the picture gives the pitch of each key -----------


SYNC_LEAD_S = 0.04


def find_sync_keys(
    notes: list[Note], ch: KeyChannel, fps: float, start_s: float = 0.0, max_shift_s: float = 0.6
) -> tuple[float, int, float]:
    """(audio->video offset, octave, fraction of notes whose key lights up).

    Every offset that samples inside the notes scores well, so the best scores form a
    range; its earliest edge is where sampling SYNC_LEAD_S after the onset first lands on
    the lit key, i.e. the true offset minus SYNC_LEAD_S."""
    pitches = np.array([n.pitch for n in notes])
    on = np.array([n.onset for n in notes])
    n_frames = ch.pressed.shape[0]
    results = []  # (score, octave, dt)
    for octave in range(-2, 9):
        col = {int(p) + 12 * octave: i for i, p in enumerate(ch.pitches)}
        idx = np.array([col.get(int(p), -1) for p in pitches])
        visible = idx >= 0
        if visible.mean() < 0.6:  # most notes must fall on the visible keyboard
            continue
        for k in range(-round(max_shift_s * fps), round(max_shift_s * fps) + 1):
            dt = start_s + k / fps
            fr = np.clip(np.round((on + dt + SYNC_LEAD_S) * fps).astype(int), 0, n_frames - 1)
            score = ch.pressed[fr[visible], idx[visible]].mean() * visible.mean()
            results.append((float(score), octave, dt))
    if not results:
        return 0.0, 0, 0.0
    top, octave, _ = max(results)
    near = [r[2] for r in results if r[1] == octave and r[0] >= top - 0.03]
    return min(near) + SYNC_LEAD_S, octave, top


def note_colours_keys(
    notes: list[Note], ch: KeyChannel, fps: float, dt: float, octave: int
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Per note: circular-mean hue (degrees, nan if none), confidence 0..1, is_black."""
    col = {int(p) + 12 * octave: i for i, p in enumerate(ch.pitches)}
    n_frames = ch.pressed.shape[0]
    hues = np.full(len(notes), np.nan)
    conf = np.zeros(len(notes))
    black = np.array([n.pitch % 12 in BLACK_SEMITONES for n in notes])
    for j, n in enumerate(notes):
        i = col.get(n.pitch)
        if i is None:
            continue
        f0 = max(0, round((n.onset + dt + 0.03) * fps))
        f1 = min(n_frames, round((n.onset + dt + min(max(n.offset - n.onset, 0.05), 0.25)) * fps) + 1)
        if f0 >= f1:
            continue
        p = ch.pressed[f0:f1, i]
        if not p.any():
            continue
        hh = np.radians(ch.hue[f0:f1, i][p])
        hues[j] = math.degrees(math.atan2(np.sin(hh).mean(), np.cos(hh).mean())) % 360
        conf[j] = p.mean()
    return hues, conf, black


# ---- durations: how long each key stays lit ----------------------------------------

DURATION_LEAD_S = 0.03  # look this long after the onset for the start of the run
MAX_GAP_FRAMES = 1  # dark frames inside a run that are ignored (flicker, compression)
HUE_JUMP_DEG = 60  # a colour change this large on the same key ends the run


def _hue_diff(a: float, b: float) -> float:
    d = abs(a - b) % 360
    return min(d, 360 - d)


def run_duration(
    lit: np.ndarray, hue: np.ndarray, fps: float, onset_v: float, stop_v: float | None
) -> tuple[float, float] | None:
    """Key-press duration from one key's per-frame `lit` (bool) and `hue` (degrees, nan
    where dark), for a note that starts at video time `onset_v` (seconds). The run is cut
    at `stop_v` (the next strike of the same key) if given. Returns (seconds, confidence)
    or None when the key is not lit at the onset."""
    n = len(lit)
    f0 = round((onset_v + DURATION_LEAD_S) * fps)
    start = next((f for f in (f0, f0 + 1) if 0 <= f < n and lit[f]), None)
    if start is None:
        return None
    f_stop = n if stop_v is None else max(start + 1, min(n, round(stop_v * fps)))
    start_hue = hue[start]
    last, gap, jumps, merged = start, 0, 0, False
    f = start + 1
    while f < f_stop:
        if lit[f]:
            if not np.isnan(start_hue) and not np.isnan(hue[f]) and _hue_diff(hue[f], start_hue) > HUE_JUMP_DEG:
                jumps += 1
                if jumps >= 2:  # two frames in another colour: the other hand took the key
                    break
            else:
                jumps = 0
                last = f
            gap = 0
        else:
            gap += 1
            if gap > MAX_GAP_FRAMES:
                break
        f += 1
    else:
        merged = stop_v is not None and f_stop < n and lit[f_stop - 1]
    dur = (last + 1) / fps - onset_v
    if merged:  # one solid bar for two strikes: the key went up just before the next one
        dur = stop_v - onset_v - 1 / fps
    conf = 1.0
    if merged:
        conf = 0.6
    elif last - start + 1 <= 2:
        conf = 0.5
    return max(dur, 1 / fps), conf


def _next_same_pitch(notes: list[Note]) -> list[float | None]:
    """For every note, the onset of the next note on the same key (None if none)."""
    out: list[float | None] = [None] * len(notes)
    last: dict[int, int] = {}
    for j in sorted(range(len(notes)), key=lambda j: notes[j].onset, reverse=True):
        k = last.get(notes[j].pitch)
        out[j] = notes[k].onset if k is not None and notes[k].onset > notes[j].onset + 1e-3 else None
        last[notes[j].pitch] = j
    return out


def note_durations_keys(
    notes: list[Note], ch: KeyChannel, fps: float, dt: float, octave: int
) -> dict[int, tuple[float, float]]:
    """Key-press durations from the lit keys of the keyboard found in the picture."""
    col = {int(p) + 12 * octave: i for i, p in enumerate(ch.pitches)}
    nxt = _next_same_pitch(notes)
    out = {}
    for j, n in enumerate(notes):
        i = col.get(n.pitch)
        if i is None:
            continue
        stop = None if nxt[j] is None else nxt[j] + dt
        r = run_duration(ch.pressed[:, i], ch.hue[:, i], fps, n.onset + dt, stop)
        if r is not None:
            out[j] = r
    return out


def note_durations_line(
    notes: list[Note], s: VideoSamples, dt: float, a: float, b: float
) -> dict[int, tuple[float, float]]:
    """Key-press durations from the falling bars crossing the hit line."""
    nxt = _next_same_pitch(notes)
    out = {}
    for j, n in enumerate(notes):
        x = round(a * key_pos(n.pitch) + b)
        if not 1 <= x <= s.width - 2:
            continue
        m = s.line[:, x - 1 : x + 2]
        lit = m.any(axis=1)
        hue = np.where(m[:, 1], s.line_hue[:, x].astype(np.float32) * 2.0, np.nan)
        stop = None if nxt[j] is None else nxt[j] + dt
        r = run_duration(lit, hue, s.fps, n.onset + dt, stop)
        if r is not None:
            out[j] = r
    return out


# ---- colours to hands ---------------------------------------------------------------


def _ang(a, b):
    d = np.abs(np.asarray(a) - np.asarray(b)) % 360
    return np.minimum(d, 360 - d)


def cluster_hands(
    notes: list[Note], hues: np.ndarray, conf: np.ndarray, black: np.ndarray
) -> tuple[dict[int, Hint], dict]:
    """Two-means on the hue circle. Returns hints ({} if the colours do not separate hands)."""
    use = np.flatnonzero((conf >= 0.4) & ~np.isnan(hues))
    info: dict = {"coloured_notes": len(use)}
    if len(use) < 16:
        info["reason"] = "terlalu sedikit not berwarna"
        return {}, info
    h = hues[use]
    # init: the hue farthest from the circular mean, and the one farthest from that
    m = math.degrees(math.atan2(np.sin(np.radians(h)).mean(), np.cos(np.radians(h)).mean()))
    c1 = h[np.argmax(_ang(h, m))]
    c2 = h[np.argmax(_ang(h, c1))]
    for _ in range(15):
        lab = _ang(h, c1) > _ang(h, c2)  # True -> cluster 2
        if lab.all() or (~lab).all():
            break
        for k in (0, 1):
            sel = np.radians(h[lab == bool(k)])
            c = math.degrees(math.atan2(np.sin(sel).mean(), np.cos(sel).mean())) % 360
            if k == 0:
                c1 = c
            else:
                c2 = c
    lab = _ang(h, c1) > _ang(h, c2)
    share2 = lab.mean()
    sep = float(_ang(c1, c2))
    spread = float(np.where(lab, _ang(h, c2), _ang(h, c1)).mean())
    info.update(hue_a=round(float(c1)), hue_b=round(float(c2)), separation=round(sep), spread=round(spread),
                share_b=round(float(share2), 2))
    if sep < 40 or spread > 25 or min(share2, 1 - share2) < 0.08 or min(lab.sum(), (~lab).sum()) < 6:
        info["reason"] = "tidak ada dua warna yang jelas"
        return {}, info
    # The two colours must not just be "white-key colour" vs "black-key colour" of one hand.
    b = black[use].astype(float)
    if b.std() > 0 and lab.std() > 0:
        phi = float(np.corrcoef(b, lab.astype(float))[0, 1])
        info["black_key_correlation"] = round(phi, 2)
        if abs(phi) > 0.8:
            info["reason"] = "warna berbeda hanya antara tuts putih dan hitam"
            return {}, info

    pitches = np.array([notes[i].pitch for i in use])
    right_is_b = pitches[lab].mean() > pitches[~lab].mean()
    c_right, c_left = (c2, c1) if right_is_b else (c1, c2)
    info.update(hue_right=round(float(c_right)), hue_left=round(float(c_left)))

    hints: dict[int, Hint] = {}
    for j in np.flatnonzero(~np.isnan(hues)):
        dr, dl = float(_ang(hues[j], c_right)), float(_ang(hues[j], c_left))
        if min(dr, dl) > 35 or abs(dr - dl) < 15:
            continue  # a colour that is neither hand: leave it to the rules
        hints[int(j)] = Hint(RIGHT if dr < dl else LEFT, float(min(1.0, conf[j] + 0.2)))
    info["hinted_notes"] = len(hints)
    return hints, info


MIN_MATCH = 0.35  # fraction of audio notes that must be found in the video


def analyse(video: Path, notes: list[Note], start_s: float = 0.0) -> VideoHandsResult:
    """Hand hints for `notes` (times relative to the trimmed audio, which starts at start_s).

    Two ways to find each note in the picture, the one that matches more notes wins:
    - falling notes at the hit line, with the pitch -> x mapping learned from the data;
    - lit keys of the keyboard found in the picture."""
    if not notes:
        return VideoHandsResult(NO_MATCH, details={"reason": "tidak ada not"})
    median = median_frame(video)
    kb = detect_keyboard(median)
    hit_y = find_hit_line(video, kb)
    details: dict = {"keyboard_found": kb is not None, "hit_line": hit_y}
    if kb is None and hit_y is None:
        return VideoHandsResult(NO_KEYBOARD, details=details)
    s = read_video(video, median, hit_y, kb)

    options = []  # (score, name, colour function)
    if s.line is not None:
        ev_t, ev_x = line_events(s)
        fit = fit_line_mapping(notes, ev_t, ev_x, s.fps, s.width, start_s)
        details["falling_notes"] = None if fit is None else {
            "offset_s": round(fit[0] - start_s, 3), "match": round(fit[3], 2)}
        if fit is not None:
            dt, a, b, score = fit
            options.append((
                score, "falling", dt,
                lambda dt=dt, a=a, b=b: note_colours_line(notes, s, dt, a, b),
                lambda dt=dt, a=a, b=b: note_durations_line(notes, s, dt, a, b),
            ))
    if s.keys is not None:
        dt, octave, score = find_sync_keys(notes, s.keys, s.fps, start_s)
        details["lit_keys"] = {"offset_s": round(dt - start_s, 3), "match": round(score, 2), "octave": octave}
        options.append((
            score, "keys", dt,
            lambda dt=dt, o=octave: note_colours_keys(notes, s.keys, s.fps, dt, o),
            lambda dt=dt, o=octave: note_durations_keys(notes, s.keys, s.fps, dt, o),
        ))
    if not options:
        return VideoHandsResult(NO_KEYBOARD, details=details)
    score, source, dt, colours, durations_fn = max(options, key=lambda o: o[0])
    details.update(source=source, offset_s=round(dt - start_s, 3), match=round(score, 2))
    if score < MIN_MATCH:
        return VideoHandsResult(NO_MATCH, details=details)
    hues, conf, black = colours()
    hints, info = cluster_hands(notes, hues, conf, black)
    details.update(info)
    # durations do not need hand colours: a keyboard that matches the audio is enough
    durations = durations_fn()
    details["duration_notes"] = len(durations)
    return VideoHandsResult(COLORS if hints else NO_COLORS, hints, details, durations)
