// MIDI editor: a still Synthesia-style view (x = pitch, y = time, later is higher) where notes
// are selected, moved, resized, copied, deleted and saved as a new version.
// Key layout, colours and keyboard drawing come from keyboard.js.
// The browser works on JSON only; Python reads and writes the MIDI files (backend/editing.py).
// Note objects are never changed in place: an edit makes new objects, so an undo step is just
// the previous array (cheap, even for 10 000 notes).

const $ = (id) => document.getElementById(id);
const params = new URLSearchParams(location.search);
const jobId = params.get("job");
let version = params.get("version"); // null = the original (never overwritten)

const LO = 21, HI = 108; // the editor always shows the full piano
const MIN_LEN = 0.02; // seconds
const MAX_UNDO = 200;
const NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"];
const pitchName = (p) => NAMES[p % 12] + (Math.floor(p / 12) - 1);
const handColors = (hand) => HAND_COLORS[hand === "R" ? 0 : 1];
const r3 = (x) => Math.round(x * 1000) / 1000;
const r2 = (x) => Math.round(x * 100) / 100;
const clamp = (x, a, b) => Math.max(a, Math.min(b, x));

// ---- state -----------------------------------------------------------------

let notes = []; // sorted by start; never mutated in place once stored
let maxDur = 0;
let savedNotes = notes; // dirty = notes !== savedNotes
let pedal = [];
let versionNames = [];
let undoStack = [];
let redoStack = [];
let sel = new Set();
let hoverId = null;
let hoverEdge = null;
let clipboard = null; // { notes, base }
let nextId = 1;
let ready = false;
let saving = false;
let songTitle = "";
const flash = new Map(); // id -> start time (ms) of the white flash

let playhead = 0; // song time at the keyboard line
let windowS = 5; // seconds visible above the keyboard
let drag = null;
let mouse = null; // {x, y} over the view canvas
let hoverKey = null;
const pressed = new Map(); // pitch -> time (ms) until which the key shows as pressed
let nudge = null; // {key, at} to merge repeated arrow presses into one undo step

function setNotes(arr) {
  arr.sort((a, b) => a.start - b.start || a.pitch - b.pitch);
  notes = arr;
  maxDur = 0;
  for (const n of arr) maxDur = Math.max(maxDur, n.end - n.start);
}

function songEnd() {
  let e = 0;
  for (const n of notes) e = Math.max(e, n.end);
  return e;
}

// ---- undo / redo -----------------------------------------------------------

function commit(newNotes, merge = null) {
  const merged = merge && nudge && nudge.key === merge && performance.now() - nudge.at < 800 && undoStack.length;
  if (!merged) {
    undoStack.push(notes);
    if (undoStack.length > MAX_UNDO) undoStack.shift();
  }
  nudge = merge ? { key: merge, at: performance.now() } : null;
  redoStack = [];
  setNotes(newNotes);
  afterChange();
}

function pruneSelection() {
  const ids = new Set(notes.map((n) => n.id));
  for (const id of [...sel]) if (!ids.has(id)) sel.delete(id);
}

function undo() {
  if (!undoStack.length || drag) return;
  redoStack.push(notes);
  setNotes(undoStack.pop());
  nudge = null;
  afterChange();
}

function redo() {
  if (!redoStack.length || drag) return;
  undoStack.push(notes);
  setNotes(redoStack.pop());
  nudge = null;
  afterChange();
}

function afterChange() {
  pruneSelection();
  seqDirty = true;
  updateUI();
}

const isDirty = () => notes !== savedNotes;

// ---- geometry --------------------------------------------------------------

const view = $("view");
const ruler = $("ruler");
const ctx = view.getContext("2d");
const rctx = ruler.getContext("2d");
const V = { w: 0, h: 0, rw: 0, keys: null, kbH: 0, fallH: 0, pps: 1 };

function resize() {
  const dpr = window.devicePixelRatio || 1;
  const r = view.getBoundingClientRect();
  const rr = ruler.getBoundingClientRect();
  if (!r.width || !r.height) return;
  for (const [c, rect] of [[view, r], [ruler, rr]]) {
    c.width = Math.round(rect.width * dpr);
    c.height = Math.round(rect.height * dpr);
  }
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  rctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  V.w = r.width;
  V.h = r.height;
  V.rw = rr.width;
  ({ keys: V.keys, kbH: V.kbH } = keyLayout(LO, HI, V.w));
  V.fallH = V.h - V.kbH;
  V.pps = V.fallH / windowS;
}
new ResizeObserver(resize).observe(view);

const yOf = (t) => V.fallH - (t - playhead) * V.pps;
const timeAt = (y) => playhead + (V.fallH - y) / V.pps;

// Key under x: black keys first (only the upper part of the keyboard when y is given).
function pitchAtX(x, y = null) {
  const blackOk = y === null || y < V.fallH + V.kbH * 0.62;
  if (blackOk) {
    for (let p = LO; p <= HI; p++) {
      const k = V.keys[p];
      if (k.black && x >= k.x && x < k.x + k.w) return p;
    }
  }
  for (let p = LO; p <= HI; p++) {
    const k = V.keys[p];
    if (!k.black && x >= k.x && x < k.x + k.w) return p;
  }
  return x < 0 ? LO : HI;
}

function rectOf(n) {
  const key = V.keys[n.pitch];
  const pad = Math.max(1, key.w * 0.08);
  const bottom = yOf(n.start);
  const top = Math.min(yOf(n.end), bottom - 3); // very short notes stay visible and clickable
  return { x: key.x + pad, w: key.w - pad * 2, kx: key.x, kw: key.w, top, bottom, black: key.black };
}

// Notes that may be on screen: start <= end of window, end >= playhead.
function visibleNotes() {
  const t0 = playhead, t1 = playhead + windowS;
  let i = 0, j = notes.length;
  const from = t0 - maxDur;
  while (i < j) { const m = (i + j) >> 1; if (notes[m].start < from) i = m + 1; else j = m; }
  const out = [];
  for (; i < notes.length; i++) {
    const n = notes[i];
    if (n.start > t1) break;
    if (n.end >= t0) out.push(n);
  }
  return out;
}

function zoneAt(r, y) {
  const hgt = r.bottom - r.top;
  if (hgt >= 18) {
    if (y >= r.top - 3 && y <= r.top + 6) return "top";
    if (y >= r.bottom - 6 && y <= r.bottom + 3) return "bottom";
    return y > r.top && y < r.bottom ? "body" : null;
  }
  if (hgt >= 8) {
    if (y >= r.top - 5 && y <= r.top + hgt / 3) return "top";
    if (y >= r.bottom - hgt / 3 && y <= r.bottom + 5) return "bottom";
    return y > r.top && y < r.bottom ? "body" : null;
  }
  if (y >= r.top - 6 && y < r.top) return "top";
  if (y > r.bottom && y <= r.bottom + 6) return "bottom";
  return y >= r.top && y <= r.bottom ? "body" : null;
}

// The note under the mouse, with the zone: "top" (end), "bottom" (start) or "body" (move).
// The selected note wins, then the note drawn on top (black keys over white keys).
function hitTest(x, y) {
  if (y >= V.fallH) return null;
  let best = null, bestScore = -1;
  for (const n of visibleNotes()) {
    const r = rectOf(n);
    if (x < r.kx || x > r.kx + r.kw) continue;
    const zone = zoneAt(r, y);
    if (!zone) continue;
    const score = (sel.has(n.id) ? 2 : 0) + (r.black ? 1 : 0);
    if (score >= bestScore) { best = { note: n, zone }; bestScore = score; }
  }
  return best;
}

// ---- time formatting -------------------------------------------------------

function fmt(t, dec = 1) {
  const f = 10 ** dec;
  const ticks = Math.max(0, Math.round(t * f));
  const m = Math.floor(ticks / (60 * f));
  const s = (ticks - m * 60 * f) / f;
  return `${m}:${dec ? s.toFixed(dec).padStart(dec + 3, "0") : String(s).padStart(2, "0")}`;
}

const STEPS = [0.1, 0.2, 0.5, 1, 2, 5, 10, 15, 30, 60];
function rulerTicks() {
  const step = STEPS.find((s) => s * V.pps >= 40) || 60;
  const minorDiv = [0.2, 2, 15].includes(step) ? 2 : 5;
  const minor = step / minorDiv;
  const tTop = timeAt(0), tBot = timeAt(V.fallH);
  const majors = [], minors = [];
  for (let k = Math.max(0, Math.ceil((tBot - 1e-9) / minor)); k * minor <= tTop; k++) {
    const t = k * minor;
    (k % minorDiv === 0 ? majors : minors).push(t);
  }
  return { step, majors, minors };
}

// ---- drawing ---------------------------------------------------------------

function draw() {
  const { w, h, keys } = V;
  if (!w || !keys) return;
  V.pps = V.fallH / windowS;
  const { fallH } = V;
  const ticks = rulerTicks();
  const now = performance.now();

  ctx.fillStyle = "#0b0c10";
  ctx.fillRect(0, 0, w, h);
  ctx.save();
  ctx.beginPath();
  ctx.rect(0, 0, w, fallH);
  ctx.clip();

  ctx.fillStyle = "#15171d"; // time grid at every major tick
  for (const t of ticks.majors) ctx.fillRect(0, Math.round(yOf(t)), w, 1);
  drawOctaveLines(ctx, LO, HI, keys, fallH);

  const vis = visibleNotes();
  const live = drag && drag.moved ? drag : null;

  if (live && live.mode !== "band") { // where the dragged notes came from
    ctx.strokeStyle = "rgba(232,233,236,0.35)";
    ctx.lineWidth = 1;
    ctx.setLineDash([3, 3]);
    for (const n of live.base) {
      if (!live.ids.has(n.id) || n.end < playhead || n.start > playhead + windowS) continue;
      const r = rectOf(n);
      roundRect(ctx, r.x + 0.5, r.top + 1.5, r.w - 1, r.bottom - r.top - 2, Math.min(4, r.w / 4), false);
      ctx.stroke();
    }
    ctx.setLineDash([]);
  }

  const sounding = new Map(); // pitch -> hand, for the lit keys while playing
  const rects = new Map();
  for (const black of [false, true]) {
    for (const n of vis) {
      const r = rects.get(n.id) || rectOf(n);
      rects.set(n.id, r);
      if (r.black !== black) continue;
      if (r.bottom < 0 || r.top > fallH) continue;
      const [light, dark] = handColors(n.hand);
      ctx.globalAlpha = muted[n.hand] ? 0.3 : 1;
      ctx.fillStyle = black ? dark : light;
      const hh = r.bottom - r.top - 1;
      const rad = Math.min(4, r.w / 4);
      roundRect(ctx, r.x, r.top + 1, r.w, hh, rad);
      if (sel.has(n.id)) {
        ctx.fillStyle = "rgba(255,255,255,0.12)";
        roundRect(ctx, r.x, r.top + 1, r.w, hh, rad);
      }
      const f = flash.get(n.id);
      if (f !== undefined) {
        const a = 0.55 * (1 - (now - f) / 400) ** 2;
        if (a > 0 && now - f < 400) {
          ctx.fillStyle = `rgba(255,255,255,${a})`;
          roundRect(ctx, r.x, r.top + 1, r.w, hh, rad);
        } else flash.delete(n.id);
      }
      ctx.globalAlpha = 1;
      if (!muted[n.hand] && n.start <= playhead && n.end > playhead) sounding.set(n.pitch, n.hand);
    }
  }

  // outlines and handles (selected: white; hovered: soft)
  for (const n of vis) {
    const isSel = sel.has(n.id);
    if (!isSel && n.id !== hoverId) continue;
    const r = rects.get(n.id);
    const hh = r.bottom - r.top - 1;
    const rad = Math.min(4, r.w / 4);
    if (isSel) {
      ctx.strokeStyle = "#0b0c10";
      ctx.lineWidth = 1;
      roundRect(ctx, r.x - 0.5, r.top + 0.5, r.w + 1, hh + 1, rad, false);
      ctx.stroke();
      ctx.strokeStyle = "#ffffff";
      ctx.lineWidth = 2;
      roundRect(ctx, r.x + 1, r.top + 2, r.w - 2, hh - 2, rad, false);
      ctx.stroke();
    } else {
      ctx.strokeStyle = "rgba(255,255,255,0.55)";
      ctx.lineWidth = 1;
      roundRect(ctx, r.x + 0.5, r.top + 1.5, r.w - 1, hh - 1, rad, false);
      ctx.stroke();
    }
    const tall = r.bottom - r.top >= 16;
    const hw = Math.max(4, r.w - 6);
    ctx.fillStyle = "rgba(255,255,255,0.9)";
    if ((isSel && tall) || (n.id === hoverId && hoverEdge === "top")) roundRect(ctx, r.x + (r.w - hw) / 2, r.top + 3, hw, 3, 1.5);
    if ((isSel && tall) || (n.id === hoverId && hoverEdge === "bottom")) roundRect(ctx, r.x + (r.w - hw) / 2, r.bottom - 5, hw, 3, 1.5);
  }

  if (live && live.mode === "band" && live.box) {
    const b = live.box;
    ctx.fillStyle = "rgba(94,184,255,0.12)";
    ctx.fillRect(b.x, b.y, b.w, b.h);
    ctx.strokeStyle = "#5eb8ff";
    ctx.lineWidth = 1;
    ctx.setLineDash([4, 3]);
    ctx.strokeRect(b.x + 0.5, b.y + 0.5, b.w, b.h);
    ctx.setLineDash([]);
  }
  ctx.restore();

  if (!notes.length && ready) {
    ctx.fillStyle = "#8b90a0";
    ctx.font = "14px system-ui, sans-serif";
    ctx.textAlign = "center";
    ctx.fillText("Belum ada not.", w / 2, fallH / 2 - 8);
    ctx.fillText("Klik dua kali di area ini untuk menambah not.", w / 2, fallH / 2 + 12);
  }

  drawGlow(ctx, w, fallH);

  const target = live && live.mode === "move" ? live.targetKey : null;
  drawKeyboard(ctx, { lo: LO, hi: HI, keys, kbH: V.kbH, fallH, w }, (p, black) => {
    if (target && target.pitch === p) return handColors(target.hand)[black ? 1 : 0];
    const pr = pressed.get(p);
    if (pr !== undefined && (pr > now || (drag && drag.mode === "key" && drag.pitch === p))) return black ? "#2f7fc4" : "#5eb8ff";
    const hand = sounding.get(p);
    if (hand) return handColors(hand)[black ? 1 : 0];
    if (hoverKey === p) return black ? "#262a33" : "#d4d6db";
    return undefined;
  });

  if (live && live.label && mouse) drawLabel(live.label);
  drawRuler(ticks);
}

function drawLabel(text) {
  const parts = Array.isArray(text) ? text : [[text, "#e8e9ec"]];
  ctx.font = "12px system-ui, sans-serif";
  const widths = parts.map(([s]) => ctx.measureText(s).width);
  const w = widths.reduce((a, b) => a + b, 0) + 16, h = 24;
  let x = mouse.x + 14, y = mouse.y - 24;
  if (x + w > V.w) x = mouse.x - 14 - w;
  if (y < 0) y = mouse.y + 14;
  ctx.fillStyle = "#1a1d24";
  roundRect(ctx, x, y, w, h, 6);
  ctx.strokeStyle = "#2a2e38";
  ctx.lineWidth = 1;
  roundRect(ctx, x + 0.5, y + 0.5, w - 1, h - 1, 6, false);
  ctx.stroke();
  ctx.textAlign = "left";
  let cx = x + 8;
  parts.forEach(([s, color], i) => {
    ctx.fillStyle = color;
    ctx.fillText(s, cx, y + 16);
    cx += widths[i];
  });
}

function drawRuler(ticks) {
  const { rw, h, fallH } = V;
  rctx.fillStyle = "#1a1d24";
  rctx.fillRect(0, 0, rw, h);
  rctx.fillStyle = "#2a2e38";
  rctx.fillRect(rw - 1, 0, 1, h);
  rctx.save();
  rctx.beginPath();
  rctx.rect(0, 0, rw, fallH);
  rctx.clip();
  rctx.fillStyle = "#2a2e38";
  for (const t of ticks.minors) rctx.fillRect(rw - 5, Math.round(yOf(t)), 4, 1);
  rctx.fillStyle = "#8b90a0";
  rctx.font = `${rw < 50 ? 10 : 11}px system-ui, sans-serif`;
  rctx.textAlign = "right";
  rctx.textBaseline = "middle";
  for (const t of ticks.majors) {
    const y = Math.round(yOf(t));
    rctx.fillRect(rw - 9, y, 8, 1);
    rctx.fillText(ticks.step < 1 ? fmt(t, 1) : fmt(t, 0), rw - 11, y);
  }
  rctx.restore();
  // playhead pill
  const text = fmt(playhead, 1);
  rctx.font = "700 11px system-ui, sans-serif";
  const pw = rctx.measureText(text).width + 10;
  rctx.fillStyle = "#5eb8ff";
  roundRect(rctx, rw - 4 - pw, fallH - 9, pw, 18, 4);
  rctx.fillStyle = "#06121d";
  rctx.textAlign = "center";
  rctx.fillText(text, rw - 4 - pw / 2, fallH + 0.5);
  rctx.textBaseline = "alphabetic";
}

// ---- playback --------------------------------------------------------------

const player = $("player");
let seqDirty = true;
// Muted hands: left out of playback and drawn dimmed. Playback only: nothing is saved and the
// notes stay editable.
const muted = { R: false, L: false };
const audible = () => notes.filter((n) => !muted[n.hand]);
let loadedOnce = false;
let synth = null;

player.addEventListener("load", () => player.player && patchMagentaPlayer(player.player));
for (const ev of ["start", "stop"]) player.addEventListener(ev, () => updateUI());

function songTime() {
  if (player.playing && player.player?.__seekFixed && Tone.Transport.state === "started") {
    // Transport.seconds runs lookAhead ahead of what is heard (see falling.js)
    return clamp(Tone.Transport.seconds - Tone.context.lookAhead, 0, player.duration || Infinity);
  }
  return playhead;
}

// The player ignores the sustain pedal, so notes still held by the pedal are lengthened to the
// pedal-up for playback only (the saved notes keep their key-press length).
function buildSequence() {
  const downs = [], ups = [];
  let down = null;
  for (const c of pedal) {
    if (c.control !== 64) continue;
    if (c.value >= 64 && down === null) down = c.time;
    else if (c.value < 64 && down !== null) { downs.push(down); ups.push(c.time); down = null; }
  }
  if (down !== null) { downs.push(down); ups.push(songEnd() + 1); }
  const out = audible().map((n) => {
    let end = n.end;
    let lo = 0, hi = downs.length; // last pedal pressed before the note ends
    while (lo < hi) { const m = (lo + hi) >> 1; if (downs[m] <= end) lo = m + 1; else hi = m; }
    if (lo > 0 && end < ups[lo - 1]) end = ups[lo - 1];
    return { pitch: n.pitch, startTime: n.start, endTime: end, velocity: n.velocity };
  });
  return { notes: out, totalTime: out.reduce((m, n) => Math.max(m, n.endTime), 0) + 0.2 };
}

function loadSequence() {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(() => reject(new Error("timeout")), 30000);
    player.addEventListener("load", () => { clearTimeout(timer); resolve(); }, { once: true });
    player.noteSequence = buildSequence();
  });
}

let loadingSound = false;
async function togglePlay() {
  if (!ready || saving || loadingSound) return;
  if (player.playing) { player.stop(); return; }
  if (!audible().length) { toast(notes.length ? "Kedua tangan dibisukan." : "Tidak ada not untuk diputar.", true); return; }
  try {
    if (seqDirty || !loadedOnce) {
      loadingSound = true;
      $("play").textContent = "Memuat suara…";
      $("play").disabled = true;
      await loadSequence();
      seqDirty = false;
      loadedOnce = true;
    }
    if (player.player) patchMagentaPlayer(player.player);
    player.currentTime = clamp(playhead, 0, player.duration || 0);
    player.start();
  } catch (e) {
    console.error(e);
    toast("Gagal memutar suara.", true);
  } finally {
    loadingSound = false;
  }
  updateUI();
}

// Takes effect at once: while playing, playback restarts from the same moment.
async function toggleMute(hand) {
  if (loadingSound) return;
  muted[hand] = !muted[hand];
  seqDirty = true;
  updateUI();
  if (!player.playing) return;
  playhead = songTime();
  player.stop();
  if (audible().length) await togglePlay();
}

async function playKey(p) {
  try {
    await Tone.start();
    synth ||= new Tone.PolySynth(Tone.Synth, { oscillator: { type: "triangle" } }).toDestination();
    synth.volume.value = -8;
    synth.triggerAttackRelease(Tone.Frequency(p, "midi").toFrequency(), 0.5);
  } catch (e) {
    console.error(e);
    toast("Gagal memutar suara.", true);
  }
}

// ---- mouse -----------------------------------------------------------------

function localPos(e) {
  const r = view.getBoundingClientRect();
  return { x: e.clientX - r.left, y: e.clientY - r.top };
}

view.addEventListener("mousedown", (e) => {
  if (e.button !== 0 || !ready) return;
  const { x, y } = localPos(e);
  mouse = { x, y };
  if (y >= V.fallH) {
    const pitch = pitchAtX(x, y);
    pressed.set(pitch, performance.now() + 150);
    drag = { mode: "key", pitch, moved: false };
    playKey(pitch);
    return;
  }
  const hit = hitTest(x, y);
  if (hit) {
    const id = hit.note.id;
    if (e.shiftKey) {
      if (sel.has(id)) sel.delete(id); else sel.add(id);
      updateUI();
      return;
    }
    const wasSelected = sel.has(id);
    if (!wasSelected) sel = new Set([id]);
    updateUI();
    const mode = hit.zone === "top" ? "resize-end" : hit.zone === "bottom" ? "resize-start" : "move";
    drag = { mode, x0: x, y0: y, base: notes, ids: new Set(sel), grabbed: id, wasSelected, moved: false };
  } else {
    drag = { mode: "band", x0: x, y0: y, base: notes, ids: new Set(), keep: e.shiftKey ? new Set(sel) : new Set(), moved: false };
  }
});

window.addEventListener("mousemove", (e) => {
  const p = localPos(e);
  const inside = p.x >= 0 && p.y >= 0 && p.x <= V.w && p.y <= V.h;
  if (inside || drag) mouse = p; else mouse = null;
  if (drag) return dragMove(p);
  if (!inside || !ready) { hoverId = null; hoverKey = null; setReadout(); return; }
  updateHover();
});

function updateHover() {
  hoverId = null;
  hoverEdge = null;
  hoverKey = null;
  let cursor = "default";
  if (mouse.y >= V.fallH) {
    hoverKey = pitchAtX(mouse.x, mouse.y);
    cursor = "pointer";
  } else {
    const hit = hitTest(mouse.x, mouse.y);
    if (hit) {
      hoverId = hit.note.id;
      hoverEdge = hit.zone === "body" ? null : hit.zone;
      cursor = hit.zone === "body" ? "grab" : "ns-resize";
    }
  }
  view.style.cursor = cursor;
  setReadout();
}

function dragMove(p) {
  const d = drag;
  if (d.mode === "key") return;
  if (!d.moved && Math.hypot(p.x - d.x0, p.y - d.y0) < 3) return;
  d.moved = true;
  if (d.mode === "band") {
    const x = Math.min(d.x0, p.x), y = Math.min(d.y0, p.y);
    d.box = { x, y, w: Math.abs(p.x - d.x0), h: Math.abs(p.y - d.y0) };
    sel = new Set(d.keep);
    for (const n of visibleNotes()) {
      const r = rectOf(n);
      if (r.x < x + d.box.w && r.x + r.w > x && r.top < y + d.box.h && r.bottom > y) sel.add(n.id);
    }
    view.style.cursor = "crosshair";
    updateUI();
    return;
  }
  const dt = r2((d.y0 - p.y) / V.pps);
  let next;
  if (d.mode === "move") {
    let minStart = Infinity, minP = HI, maxP = LO;
    for (const n of d.base) {
      if (!d.ids.has(n.id)) continue;
      minStart = Math.min(minStart, n.start);
      minP = Math.min(minP, n.pitch);
      maxP = Math.max(maxP, n.pitch);
    }
    const ddt = Math.max(dt, r2(-minStart + 0.004));
    const dp = clamp(pitchAtX(p.x) - pitchAtX(d.x0), LO - minP, HI - maxP);
    next = d.base.map((n) => d.ids.has(n.id)
      ? { ...n, pitch: n.pitch + dp, start: r3(Math.max(0, n.start + ddt)), end: r3(n.end + ddt) } : n);
    view.style.cursor = "grabbing";
  } else if (d.mode === "resize-end") {
    next = d.base.map((n) => d.ids.has(n.id) ? { ...n, end: r3(Math.max(n.start + MIN_LEN, n.end + dt)) } : n);
    view.style.cursor = "ns-resize";
  } else {
    next = d.base.map((n) => d.ids.has(n.id) ? { ...n, start: r3(clamp(n.start + dt, 0, n.end - MIN_LEN)) } : n);
    view.style.cursor = "ns-resize";
  }
  setNotes(next);
  const g = notes.find((n) => n.id === d.grabbed);
  if (g) {
    if (d.mode === "move") {
      const more = d.ids.size > 1 ? [[`  (+${d.ids.size - 1} not)`, "#8b90a0"]] : [];
      d.label = [[`${pitchName(g.pitch)} · ${fmt(g.start, 2)}`, "#e8e9ec"], ...more];
      d.targetKey = { pitch: g.pitch, hand: g.hand };
    } else {
      d.label = `${fmt(d.mode === "resize-end" ? g.end : g.start, 2)} · ${(g.end - g.start).toFixed(2)} s`;
    }
  }
  seqDirty = true;
  updateUI();
}

window.addEventListener("mouseup", () => {
  const d = drag;
  if (!d) return;
  drag = null;
  if (d.mode === "key") return;
  if (d.mode === "band") {
    if (!d.moved && !d.keep.size) sel = new Set();
    updateUI();
    return;
  }
  if (d.moved) {
    if (notes !== d.base) { // one undo step for the whole drag
      undoStack.push(d.base);
      if (undoStack.length > MAX_UNDO) undoStack.shift();
      redoStack = [];
      nudge = null;
      afterChange();
    }
  } else if (d.mode === "move" && d.wasSelected && sel.size > 1) {
    sel = new Set([d.grabbed]);
    updateUI();
  }
  if (mouse) updateHover();
});

view.addEventListener("mouseleave", () => {
  if (drag) return;
  hoverId = null;
  hoverKey = null;
  mouse = null;
  setReadout();
});

view.addEventListener("dblclick", (e) => {
  if (!ready) return;
  const { x, y } = localPos(e);
  if (y >= V.fallH || hitTest(x, y)) return;
  const pitch = pitchAtX(x);
  const vs = notes.map((n) => n.velocity).sort((a, b) => a - b);
  const start = Math.max(0, r2(timeAt(y)));
  const n = {
    id: nextId++, pitch, start, end: r3(start + 0.25),
    velocity: vs.length ? vs[vs.length >> 1] : 80, hand: pitch > 67 ? "R" : "L",
  };
  commit([...notes, n]);
  sel = new Set([n.id]);
  flash.set(n.id, performance.now());
  updateUI();
});

view.addEventListener("wheel", (e) => {
  if (!ready) return;
  e.preventDefault();
  if (e.ctrlKey) return zoom(e.deltaY > 0 ? 1.15 : 1 / 1.15);
  // wheel down = back in time, like the preview
  movePlayhead(playhead - (e.deltaY / 400) * windowS);
}, { passive: false });

function movePlayhead(t) {
  playhead = clamp(t, 0, songEnd() + 2);
  if (player.playing) player.currentTime = playhead;
}

function zoom(f) {
  windowS = clamp(windowS * f, 1, 30);
  updateUI();
}
$("zoom-in").addEventListener("click", () => zoom(1 / 1.15));
$("zoom-out").addEventListener("click", () => zoom(1.15));

function setReadout() {
  const el = $("readout");
  if (!mouse || !ready) { el.textContent = ""; return; }
  const n = hoverId !== null ? notes.find((x) => x.id === hoverId) : null;
  if (n) {
    const hand = n.hand === "R" ? '<span class="r">Kanan</span>' : '<span class="l">Kiri</span>';
    el.innerHTML = `${pitchName(n.pitch)} · ${hand} · ${fmt(n.start, 2)} · ${(n.end - n.start).toFixed(2)} s`;
  } else if (mouse.y >= V.fallH) {
    el.textContent = pitchName(pitchAtX(mouse.x, mouse.y));
  } else {
    el.textContent = `${pitchName(pitchAtX(mouse.x))} · ${fmt(Math.max(0, timeAt(mouse.y)), 2)}`;
  }
}

// ---- editing actions -------------------------------------------------------

const selectedNotes = () => notes.filter((n) => sel.has(n.id));

function deleteSelected() {
  if (!sel.size) return;
  commit(notes.filter((n) => !sel.has(n.id)));
}

function swapHands() {
  if (!sel.size) return;
  commit(notes.map((n) => sel.has(n.id) ? { ...n, hand: n.hand === "R" ? "L" : "R" } : n));
}

function copySelected() {
  const s = selectedNotes();
  if (!s.length) return false;
  clipboard = { notes: s.map((n) => ({ ...n })), base: Math.min(...s.map((n) => n.start)) };
  return true;
}

function cutSelected() {
  if (copySelected()) deleteSelected();
}

function paste() {
  if (!clipboard) return;
  const at = r2(playhead);
  const made = clipboard.notes.map((n) => ({
    ...n, id: nextId++, start: r3(at + n.start - clipboard.base), end: r3(at + n.end - clipboard.base),
  }));
  commit([...notes, ...made]);
  sel = new Set(made.map((n) => n.id));
  const t = performance.now();
  for (const n of made) flash.set(n.id, t);
  updateUI();
}

function nudgeSelected(key, dp, dt) {
  const s = selectedNotes();
  if (!s.length) return;
  if (s.some((n) => n.pitch + dp < LO || n.pitch + dp > HI)) return;
  const minStart = Math.min(...s.map((n) => n.start));
  const ddt = Math.max(dt, -minStart);
  commit(notes.map((n) => sel.has(n.id)
    ? { ...n, pitch: n.pitch + dp, start: r3(n.start + ddt), end: r3(n.end + ddt) } : n), key);
}

// ---- keyboard --------------------------------------------------------------

document.addEventListener("keydown", (e) => {
  if ($("save-dialog").open || $("simplify-dialog").open ||["INPUT", "TEXTAREA"].includes(e.target.tagName)) return;
  const ctrl = e.ctrlKey || e.metaKey;
  const k = e.key.toLowerCase();
  if (k === "escape") {
    if (!$("help-menu").hidden) $("help-menu").hidden = true;
    else if (drag && drag.moved && drag.mode !== "band" && drag.mode !== "key") { setNotes(drag.base); drag = null; updateUI(); }
    return;
  }
  if (!ready || saving) return;
  let handled = true;
  if (ctrl && k === "z") { if (e.shiftKey) redo(); else undo(); }
  else if (ctrl && k === "y") redo();
  else if (ctrl && k === "a") { sel = new Set(notes.map((n) => n.id)); updateUI(); }
  else if (ctrl && k === "c") copySelected();
  else if (ctrl && k === "x") cutSelected();
  else if (ctrl && k === "v") paste();
  else if (ctrl && k === "s") { if (e.shiftKey || !version) openSaveAs(); else saveOver(); }
  else if (ctrl) handled = false;
  else if (k === "delete" || k === "backspace") deleteSelected();
  else if (k === "h") swapHands();
  else if (k === "l") toggleMute("L");
  else if (k === "r") toggleMute("R");
  else if (k === " ") {
    if (document.activeElement?.tagName === "BUTTON") document.activeElement.blur();
    togglePlay();
  }
  else if (k === "arrowleft") nudgeSelected("l", -1, 0);
  else if (k === "arrowright") nudgeSelected("r", 1, 0);
  else if (k === "arrowup") nudgeSelected("u", 0, e.shiftKey ? 0.1 : 0.01);
  else if (k === "arrowdown") nudgeSelected("d", 0, e.shiftKey ? -0.1 : -0.01);
  else handled = false;
  if (handled) e.preventDefault();
});

// ---- toolbar and UI state --------------------------------------------------

function setDisabled(id, off, why = "", normal = null) {
  const el = $(id);
  el.disabled = off;
  if (off && why) el.title = why;
  else if (normal !== null) el.title = normal;
}

function updateUI() {
  const dirty = isDirty();
  const playing = player.playing;
  const busy = !ready || saving;
  $("zoom-label").textContent = `${windowS.toFixed(1)} s`;
  $("sel-count").textContent = sel.size ? `${sel.size} dipilih` : "";
  $("dirty-dot").hidden = !dirty;
  document.title = `${dirty ? "● " : ""}${songTitle || "Memuat…"} – Editor`;
  const chip = $("file-chip");
  chip.textContent = version || "Asli";
  chip.classList.toggle("version", !!version);
  chip.title = version ? `Versi: ${version}` : "File asli (tidak bisa ditimpa)";
  setDisabled("undo", busy || !undoStack.length, "Tidak ada yang bisa diurungkan", "Urungkan (Ctrl+Z)");
  setDisabled("redo", busy || !redoStack.length, "Tidak ada yang bisa diulangi", "Ulangi (Ctrl+Y / Ctrl+Shift+Z)");
  setDisabled("swap", busy || !sel.size, "Pilih not dulu", "Tukar tangan not yang dipilih (H)");
  setDisabled("delete", busy || !sel.size, "Pilih not dulu", "Hapus not yang dipilih (Delete)");
  setDisabled("simplify", busy || !notes.length, "Tidak ada not", sel.size
    ? "Sederhanakan akord tebal di not yang dipilih" : "Sederhanakan akord tebal di seluruh lagu");
  if (!loadingSound) {
    setDisabled("play", busy || !notes.length, "Tidak ada not untuk diputar", "Putar dari garis waktu (Spasi)");
    $("play").textContent = playing ? "❚❚ Jeda" : "▶ Putar";
  }
  $("play").classList.toggle("on", playing);
  for (const [hand, name] of [["L", "kiri"], ["R", "kanan"]]) {
    const b = $(`mute-${hand}`);
    b.setAttribute("aria-pressed", String(muted[hand]));
    b.querySelector(".ic").textContent = muted[hand] ? "🔇" : "🔈";
    b.title = muted[hand] ? `Bunyikan lagi tangan ${name} (${hand})` : `Bisukan tangan ${name} saat diputar (${hand})`;
    b.disabled = busy;
  }
  setDisabled("zoom-out", busy || windowS >= 30);
  setDisabled("zoom-in", busy || windowS <= 1);
  const empty = !notes.length;
  setDisabled("save-as", busy || empty, "Tidak ada not untuk disimpan", "Simpan sebagai versi baru; file asli tetap ada (Ctrl+Shift+S)");
  const save = $("save");
  save.disabled = busy || !version || !dirty || empty;
  save.title = !version ? "File asli tidak bisa ditimpa. Pakai Simpan sebagai…"
    : empty ? "Tidak ada not untuk disimpan"
    : !dirty ? "Belum ada perubahan" : "Timpa versi ini (Ctrl+S)";
  save.textContent = saving ? "Menyimpan…" : "Simpan";
}

$("undo").addEventListener("click", undo);
$("redo").addEventListener("click", redo);
$("swap").addEventListener("click", swapHands);
$("delete").addEventListener("click", deleteSelected);
$("play").addEventListener("click", togglePlay);
$("mute-L").addEventListener("click", () => toggleMute("L"));
$("mute-R").addEventListener("click", () => toggleMute("R"));
$("help").addEventListener("click", (e) => { e.stopPropagation(); $("help-menu").hidden = !$("help-menu").hidden; });
document.addEventListener("click", (e) => {
  if (!$("help-menu").hidden && !$("help-menu").contains(e.target)) $("help-menu").hidden = true;
});

window.addEventListener("beforeunload", (e) => {
  if (isDirty()) { e.preventDefault(); e.returnValue = ""; }
});

// ---- simplify chords (backend/simplify.py decides which notes stay) --------

const sdlg = $("simplify-dialog");

function simplifyError() {
  const min = Number($("simplify-min").value), keep = Number($("simplify-keep").value);
  if (!Number.isInteger(min) || min < 2 || min > 10) return "Ukuran akord harus 2–10.";
  if (!Number.isInteger(keep) || keep < 1) return "Jumlah yang disisakan minimal 1.";
  if (keep >= min) return "Jumlah yang disisakan harus lebih kecil dari ukuran akord.";
  return "";
}

function showSimplifyError() {
  const msg = simplifyError();
  $("simplify-error").textContent = msg;
  $("simplify-error").hidden = !msg;
  $("simplify-confirm").disabled = !!msg;
}

function openSimplify() {
  if (!ready || saving || !notes.length) return;
  $("simplify-scope").textContent = sel.size
    ? `Hanya ${sel.size} not yang dipilih.` : "Seluruh lagu (tidak ada not yang dipilih).";
  $("simplify-confirm").textContent = "Sederhanakan";
  showSimplifyError();
  sdlg.showModal();
}

$("simplify").addEventListener("click", openSimplify);
$("simplify-cancel").addEventListener("click", () => sdlg.close());
$("simplify-min").addEventListener("input", showSimplifyError);
$("simplify-keep").addEventListener("input", showSimplifyError);

$("simplify-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  if (simplifyError()) { showSimplifyError(); return; }
  const base = notes; // an edit made meanwhile cancels this one
  const scope = sel.size ? base.filter((n) => sel.has(n.id)) : base;
  $("simplify-confirm").disabled = true;
  $("simplify-confirm").textContent = "Memproses…";
  try {
    const res = await fetch("/api/simplify", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        notes: scope.map((n) => ({ pitch: n.pitch, start: n.start, end: n.end, velocity: n.velocity, hand: n.hand })),
        min_notes: Number($("simplify-min").value),
        keep: Number($("simplify-keep").value),
      }),
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      const detail = Array.isArray(data.detail) ? data.detail[0]?.msg : data.detail;
      throw new Error(detail || res.statusText);
    }
    sdlg.close();
    if (notes !== base) { toast("Not berubah saat memproses, coba lagi.", true); return; }
    if (!data.removed) { toast("Tidak ada akord yang sebesar itu."); return; }
    const kept = new Set(data.keep.map((i) => scope[i].id));
    const removed = new Set(scope.filter((n) => !kept.has(n.id)).map((n) => n.id));
    commit(notes.filter((n) => !removed.has(n.id)));
    toast(`${data.removed} not dihapus dari akord tebal`);
  } catch (err) {
    $("simplify-error").textContent = `Gagal: ${err.message}`;
    $("simplify-error").hidden = false;
    $("simplify-confirm").disabled = false;
    $("simplify-confirm").textContent = "Sederhanakan";
  }
});

// ---- toast -----------------------------------------------------------------

let toastTimer = null;
function toast(text, isError = false) {
  const el = $("toast");
  el.className = `toast${isError ? " error" : ""}`;
  el.innerHTML = `<b>${isError ? "!" : "✓"}</b>`;
  el.append(document.createTextNode(text));
  el.hidden = false;
  el.style.opacity = "1";
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => {
    el.style.opacity = "0";
    toastTimer = setTimeout(() => { el.hidden = true; }, 160);
  }, isError ? 5000 : 2500);
}

// ---- saving ----------------------------------------------------------------

async function postVersion(name, overwrite) {
  const body = {
    name,
    overwrite,
    notes: notes.map((n) => ({ pitch: n.pitch, start: n.start, end: n.end, velocity: n.velocity, hand: n.hand })),
    pedal,
  };
  const res = await fetch(`/api/jobs/${encodeURIComponent(jobId)}/versions`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const detail = Array.isArray(data.detail) ? data.detail[0]?.msg : data.detail;
    const err = new Error(detail || res.statusText);
    err.status = res.status;
    throw err;
  }
  return data;
}

function markSaved(name) {
  version = name.trim();
  savedNotes = notes;
  if (!versionNames.some((v) => v.toLowerCase() === version.toLowerCase())) versionNames.push(version);
  const u = new URL(location.href);
  u.searchParams.set("version", version);
  history.replaceState(null, "", u);
  updateUI();
}

async function saveOver() {
  if (!version || !isDirty() || !notes.length || saving) return;
  if (!confirm(`Timpa versi "${version}" dengan hasil edit sekarang?\nFile asli tidak ikut berubah.`)) return;
  saving = true;
  updateUI();
  try {
    await postVersion(version, true);
    markSaved(version);
    toast(`Versi "${version}" disimpan`);
  } catch (e) {
    toast(`Gagal menyimpan: ${e.message}`, true);
  } finally {
    saving = false;
    updateUI();
  }
}

const dlg = $("save-dialog");
const nameInput = $("save-name");

function defaultName() {
  const used = new Set(versionNames.map((v) => v.toLowerCase()));
  for (let i = 1; ; i++) if (!used.has(`edit ${i}`)) return `edit ${i}`;
}

function nameError(raw) {
  const name = raw.trim();
  if (!name) return "Nama tidak boleh kosong.";
  if (!/^[\p{L}\p{N} _-]+$/u.test(name)) return "Hanya huruf, angka, spasi, - dan _.";
  if (name.length > 60) return "Maksimal 60 karakter.";
  if (versionNames.some((v) => v.toLowerCase() === name.toLowerCase())) return `Nama "${name}" sudah dipakai. Pilih nama lain.`;
  return "";
}

function showNameError(msg) {
  $("save-error").textContent = msg;
  $("save-error").hidden = !msg;
  nameInput.classList.toggle("invalid", !!msg);
  $("save-confirm").disabled = !!msg || saving;
}

function openSaveAs() {
  if (!ready || saving || !notes.length) return;
  nameInput.value = defaultName();
  nameInput.readOnly = false;
  $("save-cancel").disabled = false;
  $("save-confirm").textContent = "Simpan";
  showNameError("");
  dlg.showModal();
  nameInput.select();
}

nameInput.addEventListener("input", () => showNameError(nameError(nameInput.value)));
$("save-cancel").addEventListener("click", () => dlg.close());
$("save-as").addEventListener("click", openSaveAs);
$("save").addEventListener("click", saveOver);

$("save-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const err = nameError(nameInput.value);
  if (err || saving) { showNameError(err); return; }
  const name = nameInput.value.trim();
  saving = true;
  nameInput.readOnly = true;
  $("save-cancel").disabled = true;
  $("save-confirm").disabled = true;
  $("save-confirm").textContent = "Menyimpan…";
  updateUI();
  try {
    await postVersion(name, false);
    saving = false;
    dlg.close();
    markSaved(name);
    toast(`Tersimpan sebagai "${name}"`);
  } catch (e2) {
    saving = false;
    nameInput.readOnly = false;
    $("save-cancel").disabled = false;
    $("save-confirm").textContent = "Simpan";
    if (e2.status === 409) {
      if (!versionNames.includes(name)) versionNames.push(name);
      showNameError(`Nama "${name}" sudah dipakai. Pilih nama lain.`);
    } else {
      showNameError(`Gagal menyimpan: ${e2.message}`);
      $("save-confirm").disabled = false;
    }
  }
  updateUI();
});

// ---- loading ---------------------------------------------------------------

function showError(msg, { original = false, retry = true } = {}) {
  ready = false;
  $("loading").hidden = true;
  $("error").hidden = false;
  $("error-msg").textContent = msg;
  const link = $("open-original");
  link.hidden = !original;
  link.href = `/editor.html?job=${encodeURIComponent(jobId || "")}`;
  $("retry").hidden = !retry;
  updateUI();
}

async function load() {
  if (!jobId) { showError("Tidak ada lagu yang dipilih.", { retry: false }); return; }
  $("loading").hidden = false;
  $("error").hidden = true;
  const q = version ? `?version=${encodeURIComponent(version)}` : "";
  try {
    const res = await fetch(`/api/jobs/${encodeURIComponent(jobId)}/notes${q}`);
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      if (res.status === 404 && version) { showError(`Versi "${version}" tidak ditemukan.`, { original: true, retry: false }); return; }
      if (res.status === 404) { showError("Job tidak ditemukan. Mungkin sudah dihapus.", { retry: false }); return; }
      if (res.status === 409) { showError("Transkripsi belum selesai. Coba lagi setelah selesai."); return; }
      showError(`Gagal memuat: ${data.detail || res.statusText}`);
      return;
    }
    fetch(`/api/jobs/${encodeURIComponent(jobId)}/versions`)
      .then((r) => (r.ok ? r.json() : []))
      .then((list) => { versionNames = list.map((v) => v.name); })
      .catch(() => {});
    songTitle = data.title || "Lagu";
    $("title").textContent = songTitle;
    $("title").title = songTitle;
    pedal = data.pedal || [];
    setNotes(data.notes.map((n) => ({
      id: nextId++, pitch: n.pitch, start: n.start, end: n.end, velocity: n.velocity, hand: n.hand,
    })));
    savedNotes = notes;
    undoStack = [];
    redoStack = [];
    sel = new Set();
    seqDirty = true;
    playhead = 0;
    $("loading").hidden = true;
    ready = true;
    updateUI();
  } catch (e) {
    showError(`Gagal memuat: ${e.message}`);
  }
}

$("retry").addEventListener("click", load);

updateUI();
load();

(function loop() {
  if (!document.hidden) {
    if (player.playing) playhead = clamp(songTime(), 0, songEnd() + 2);
    draw();
  }
  requestAnimationFrame(loop);
})();
