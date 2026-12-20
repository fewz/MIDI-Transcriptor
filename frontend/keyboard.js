// Shared by the Synthesia preview (falling.js) and the editor (editor.js):
// key layout, hand colours, keyboard drawing and the magenta seek patch.

const BLACK = new Set([1, 3, 6, 8, 10]);
const isBlack = (p) => BLACK.has(p % 12);
// [light, dark] per MIDI track. A 2-track file is the hand split (pipeline.py):
// track 0 = right hand (green), track 1 = left hand (blue). One track: blue.
const HAND_COLORS = [
  ["#5fd39a", "#2f9a68"],
  ["#5eb8ff", "#2f7fc4"],
  ["#ffb35e", "#c47f2f"],
  ["#d48bff", "#9a52c4"],
];
const SINGLE_COLOR = ["#5eb8ff", "#2f7fc4"];

// x position and width of every key from lo to hi in a canvas `w` wide, plus the keyboard height
function keyLayout(lo, hi, w) {
  let whites = 0;
  for (let p = lo; p <= hi; p++) if (!isBlack(p)) whites++;
  const ww = w / whites;
  const bw = ww * 0.6;
  const kbH = Math.min(110, Math.max(60, ww * 5.5));
  const keys = {};
  let x = 0;
  for (let p = lo; p <= hi; p++) {
    if (isBlack(p)) keys[p] = { x: x - bw / 2, w: bw, black: true };
    else { keys[p] = { x, w: ww, black: false }; x += ww; }
  }
  return { keys, kbH };
}

// octave guide lines at every C
function drawOctaveLines(ctx, lo, hi, keys, fallH) {
  ctx.fillStyle = "#1a1d24";
  for (let p = lo; p <= hi; p++) {
    if (p % 12 === 0) ctx.fillRect(keys[p].x, 0, 1, fallH);
  }
}

// glow line where notes hit the keys
function drawGlow(ctx, w, fallH) {
  const grad = ctx.createLinearGradient(0, fallH - 12, 0, fallH);
  grad.addColorStop(0, "rgba(94,184,255,0)");
  grad.addColorStop(1, "rgba(94,184,255,0.35)");
  ctx.fillStyle = grad;
  ctx.fillRect(0, fallH - 12, w, 12);
}

// Keyboard at y = fallH: white keys, then black keys, then the blue line on top.
// keyFill(pitch, black) may return a colour to light a key; undefined = idle colour.
function drawKeyboard(ctx, g, keyFill) {
  const { lo, hi, keys, kbH, fallH, w } = g;
  const kbY = fallH;
  for (let p = lo; p <= hi; p++) {
    const key = keys[p];
    if (key.black) continue;
    ctx.fillStyle = keyFill(p, false) || "#e8e9ec";
    ctx.fillRect(key.x + 0.5, kbY, key.w - 1, kbH);
    if (p % 12 === 0 && key.w > 14) {
      ctx.fillStyle = "#8b90a0";
      ctx.font = `${Math.min(11, key.w * 0.5)}px system-ui, sans-serif`;
      ctx.textAlign = "center";
      ctx.fillText(`C${p / 12 - 1}`, key.x + key.w / 2, kbY + kbH - 6);
    }
  }
  for (let p = lo; p <= hi; p++) {
    const key = keys[p];
    if (!key.black) continue;
    ctx.fillStyle = keyFill(p, true) || "#16181d";
    ctx.fillRect(key.x, kbY, key.w, kbH * 0.62);
  }
  ctx.fillStyle = "#5eb8ff";
  ctx.fillRect(0, kbY, w, 2);
}

function roundRect(ctx, x, y, w, h, r, fill = true) {
  r = Math.min(r, h / 2, w / 2);
  ctx.beginPath();
  ctx.moveTo(x + r, y);
  ctx.arcTo(x + w, y, x + w, y + h, r);
  ctx.arcTo(x + w, y + h, x, y + h, r);
  ctx.arcTo(x, y + h, x, y, r);
  ctx.arcTo(x, y, x + w, y, r);
  ctx.closePath();
  if (fill) ctx.fill();
}

// Fix for magenta's Player (bundled inside html-midi-player 1.5.0):
// start(seq, qpm, offset) starts Tone.Transport at 0 and shifts the Part by `offset`,
// but seekTo(t) sets Transport.seconds = t without that shift. After "play from the
// middle, then seek" the music jumps to t + offset and the end-of-song stop (scheduled
// at transport = totalTime) fires at the wrong moment, leaving silence.
// Patched so the Transport always equals song time: start at offset 0, then jump.
function patchMagentaPlayer(player) {
  const proto = Object.getPrototypeOf(Object.getPrototypeOf(player)); // base Player
  if (!proto || proto.__seekFixed || typeof proto.start !== "function") return;
  const start = proto.start;
  proto.start = function (seq, qpm, offset = 0) {
    this.__total = seq.totalTime;
    const done = start.call(this, seq, qpm, 0);
    if (offset > 0) Tone.Transport.seconds = offset;
    return done;
  };
  const seekTo = proto.seekTo;
  proto.seekTo = function (t) {
    // Never jump past the scheduled stop, or it would never fire and the player hangs.
    const max = (this.__total || Infinity) - 0.05;
    return seekTo.call(this, Math.max(0, Math.min(t, max)));
  };
  proto.__seekFixed = true;
}
