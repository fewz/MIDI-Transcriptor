// Synthesia-style view: notes fall from the top onto a keyboard at the bottom.
// Draws the notes of setSource(url) and follows the <midi-player>'s playback time.
// Mouse wheel over the canvas seeks; Ctrl + wheel zooms (seconds visible).
// Key layout, colours and keyboard drawing are in keyboard.js.

class FallingNotes {
  constructor(canvas, player) {
    this.canvas = canvas;
    this.ctx = canvas.getContext("2d");
    this.player = player;
    this.notes = [];
    this.colorOf = () => SINGLE_COLOR;
    this.maxDur = 0;
    this.window = 3; // seconds of music visible above the keyboard
    this.lo = 21;
    this.hi = 108;
    this.lastStamp = 0;
    this.visible = true;

    player.addEventListener("load", () => this.player.player && patchMagentaPlayer(this.player.player));
    canvas.addEventListener("wheel", (e) => this.onWheel(e), { passive: false });
    new ResizeObserver(() => this.resize()).observe(canvas);
    this.resize();
    const loop = () => {
      if (this.visible) this.draw();
      requestAnimationFrame(loop);
    };
    requestAnimationFrame(loop);
  }

  // Notes to draw come from their own file (key-press durations); the player plays another.
  async setSource(url) {
    const token = (this.loadToken = (this.loadToken || 0) + 1);
    let seq;
    try {
      seq = await core.urlToNoteSequence(url);
    } catch (e) {
      console.error("falling notes: cannot load", url, e);
      return;
    }
    if (token === this.loadToken) this.load(seq);
  }

  load(seq) {
    this.notes = (seq?.notes || [])
      .filter((n) => n.pitch >= 21 && n.pitch <= 108)
      .map((n) => ({ pitch: n.pitch, start: n.startTime, end: n.endTime, track: n.instrument || 0 }))
      .sort((a, b) => a.start - b.start);
    this.maxDur = this.notes.reduce((m, n) => Math.max(m, n.end - n.start), 0);
    const tracks = new Set(this.notes.map((n) => n.track)).size;
    this.colorOf = (track) => (tracks > 1 ? HAND_COLORS[track % HAND_COLORS.length] : SINGLE_COLOR);
    // Fit the keyboard to the notes used (at least 4 octaves), starting/ending on white keys.
    let lo = 108, hi = 21;
    for (const n of this.notes) { lo = Math.min(lo, n.pitch); hi = Math.max(hi, n.pitch); }
    if (lo > hi) { lo = 48; hi = 84; }
    lo = Math.max(21, lo - 2); hi = Math.min(108, hi + 2);
    while (hi - lo < 48) { if (lo > 21) lo--; if (hi < 108 && hi - lo < 48) hi++; if (lo === 21 && hi === 108) break; }
    while (isBlack(lo)) lo--;
    while (isBlack(hi)) hi++;
    this.lo = lo;
    this.hi = hi;
    this.layout();
  }

  resize() {
    const dpr = window.devicePixelRatio || 1;
    const r = this.canvas.getBoundingClientRect();
    if (!r.width) return;
    this.canvas.width = Math.round(r.width * dpr);
    this.canvas.height = Math.round(r.height * dpr);
    this.ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    this.w = r.width;
    this.h = r.height;
    this.layout();
  }

  // x position and width of every key in the current range
  layout() {
    if (!this.w) return;
    ({ keys: this.keys, kbH: this.kbH } = keyLayout(this.lo, this.hi, this.w));
  }

  // While playing, read the audio clock (Tone.Transport == song time, see the patch above).
  // The player's own currentTime only moves at note onsets, through Tone.Draw callbacks that
  // are dropped when frames are late, so it stalls during rests and in slow frames.
  time() {
    const p = this.player;
    if (p.playing && p.player?.__seekFixed && Tone.Transport.state === "started") {
      // Transport.seconds runs lookAhead ahead of what is heard.
      const t = Math.max(0, Math.min(p.duration, Tone.Transport.seconds - Tone.context.lookAhead));
      this.syncSeekBar(t);
      return t;
    }
    return p.currentTime || 0;
  }

  // Keep the player's seek bar on the real time too (it uses the same note callbacks), so
  // stop + play resumes where the music actually is. Internals of html-midi-player 1.5.0.
  syncSeekBar(t) {
    const p = this.player;
    const now = performance.now();
    if (p.seeking || !p.seekBar || now - this.lastStamp < 250) return;
    this.lastStamp = now;
    p.seekBar.value = String(t);
    if (p.currentTimeLabel) {
      const s = Math.floor(t);
      p.currentTimeLabel.textContent = `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
    }
  }

  onWheel(e) {
    if (!this.notes.length) return;
    e.preventDefault();
    if (e.ctrlKey) {
      this.window = Math.min(10, Math.max(1, this.window * (e.deltaY > 0 ? 1.15 : 1 / 1.15)));
      return;
    }
    const dur = this.player.duration || 0;
    // Wheel down = music moves down = go back in time, like scrolling the notes.
    const t = (this.player.currentTime || 0) - (e.deltaY / 400) * this.window;
    this.player.currentTime = Math.min(dur, Math.max(0, t));
  }

  draw() {
    const { ctx, w, h, keys } = this;
    if (!w || !keys) return;
    const t = this.time();
    const fallH = h - this.kbH;
    const pps = fallH / this.window;

    ctx.fillStyle = "#0b0c10";
    ctx.fillRect(0, 0, w, h);

    drawOctaveLines(ctx, this.lo, this.hi, keys, fallH);

    // first note that may still be visible: start >= t - maxDur
    let i = 0, j = this.notes.length;
    const from = t - this.maxDur;
    while (i < j) { const m = (i + j) >> 1; if (this.notes[m].start < from) i = m + 1; else j = m; }

    const active = new Map(); // pitch -> track
    const tEnd = t + this.window;
    // white-key notes first so black-key notes are drawn on top
    for (const pass of [false, true]) {
      for (let k = i; k < this.notes.length; k++) {
        const n = this.notes[k];
        if (n.start > tEnd) break;
        if (n.end < t) continue;
        const key = keys[n.pitch];
        if (!key || key.black !== pass) continue;
        const [light, dark] = this.colorOf(n.track);
        const y1 = fallH - (n.start - t) * pps;
        const y0 = Math.max(0, fallH - (n.end - t) * pps);
        const bottom = Math.min(fallH, y1);
        if (bottom - y0 < 1) continue;
        const pad = Math.max(1, key.w * 0.08);
        ctx.fillStyle = pass ? dark : light;
        // 1px gap at the top so repeated notes on one key stay separate bars
        roundRect(ctx, key.x + pad, y0 + 1, key.w - pad * 2, bottom - y0 - 1, Math.min(4, key.w / 4));
        if (n.start <= t && n.end > t) active.set(n.pitch, n.track);
      }
    }

    drawGlow(ctx, w, fallH);
    drawKeyboard(ctx, { lo: this.lo, hi: this.hi, keys, kbH: this.kbH, fallH, w }, (p, black) => {
      const tr = active.get(p);
      return tr === undefined ? undefined : this.colorOf(tr)[black ? 1 : 0];
    });
  }
}

window.FallingNotes = FallingNotes;
