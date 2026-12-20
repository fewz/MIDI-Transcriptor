# Design: MIDI editor

Plan: `docs/plans/midi-editor.md`. This spec covers the editor page (`frontend/editor.html`) and the
additions to the main page. The engineer writes all code; this file fixes the look.

## Concept
- **The editor is the Synthesia preview, held still and made clickable.** Same dark stage
  (`#0b0c10`), same octave lines, same rounded note bars, same green/blue hand colours, same
  keyboard and blue line at the keyboard top.
  - Why: the user already reads songs in that view; editing in the same picture means nothing new
    to learn, and "what I edit" = "what I saw in the preview".
- **Editing marks are white or neutral, never a new hue.** Selection = white outline, hover = soft
  white outline, rubber band = accent blue (the app's UI colour, not a hand colour).
  - Why: green and blue already mean "right" and "left". A coloured selection (e.g. yellow fill)
    would hide which hand a note belongs to, which is exactly what the user edits.
- **A full-window tool page, not a 900px card.** The main page is a narrow column; the editor needs
  every pixel of width for 88 keys and every pixel of height for time.
- Reuse the main page's tokens (`--bg`, `--panel`, `--line`, `--text`, `--muted`, `--accent`,
  `--ok`, `--err`), button shapes and font (`system-ui`). `editor.html` links `style.css` and adds an
  `editor.css` (or a section in `style.css`, engineer's choice) for the classes below.

## Tokens used (all exist already unless marked new)
| Token | Value | Used for |
|---|---|---|
| `--bg` | `#111318` | page background, tool buttons, inputs |
| `--panel` | `#1a1d24` | header/toolbar/footer, ruler, dialogs, toast |
| `--line` | `#2a2e38` | borders, separators, minor ruler ticks |
| `--text` | `#e8e9ec` | text, white keys |
| `--muted` | `#8b90a0` | secondary text, ruler labels, major ticks |
| `--accent` | `#5eb8ff` | primary buttons, playhead, rubber band, focus |
| `--ok` / `--err` | `#5fd39a` / `#ff6b6b` | saved toast / errors, delete hover |
| stage | `#0b0c10` | time area background (as `.falling`) |
| octave line | `#1a1d24` | 1px line at every C (as preview) |
| HAND_COLORS[0] | `#5fd39a` / `#2f9a68` | right hand, light (white-key notes) / dark (black-key notes) |
| HAND_COLORS[1] | `#5eb8ff` / `#2f7fc4` | left hand, light / dark |
| `--dirty` (new) | `#ffb35e` | unsaved-changes dot (HAND_COLORS[2] light; orange = "attention", not error) |
| time grid (new) | `#15171d` | 1px horizontal line at each major ruler tick, across the stage |

---

## 1. Editor page layout

```
┌──────────────────────────────────────────────────────────────────────────────┐
│ ← Kembali   Judul lagu yang panjang…   [Asli] ●                     header 52 │
├──────────────────────────────────────────────────────────────────────────────┤
│ ↶ Urungkan ↷ Ulangi │ ●Kiri ↔ Kanan● Hapus │ ▶ Putar │ − 5.0 s + │ 3 dipilih  │
│                                                  ? │ Simpan │ Simpan sebagai… │ toolbar 48
├──────┬───────────────────────────────────────────────────────────────────────┤
│ 0:14 │                 ▮                                                      │
│      │        ▮        ▮      ▮                                               │
│ 0:13 │        ▮   ▮          ▮        falling-notes canvas (flex: 1)          │
│      │   ▮        ▮    ▮                                                      │
│ 0:12 │   ▮    ▮                                                               │
│[0:11.4]━━━━━━━━━━━━━━━━━━━━━━━ playhead (2px accent) ━━━━━━━━━━━━━━━━━━━━━━━━│
│      │ keyboard A0..C8                                                       │
├──────┴───────────────────────────────────────────────────────────────────────┤
│ Klik = pilih · Shift+klik … · Spasi = putar        E4 · Kanan · 0:12.34 · 0.46 s│ footer 28
└──────────────────────────────────────────────────────────────────────────────┘
```

### Page frame
- `body.editor`: `height: 100vh; display: grid; grid-template-rows: auto auto 1fr auto; overflow: hidden`.
  No `<main>` max-width.
- Stage row: `padding: 0 16px 12px; min-height: 0`. Inside: a container
  `display: grid; grid-template-columns: 56px 1fr; border: 1px solid var(--line); border-radius: 8px;
  overflow: hidden; background: #0b0c10`.
  - Column 1: ruler `<canvas>` (56px wide, full height).
  - Column 2: notes `<canvas>` (time area + keyboard, as the preview canvas).
  - Why two canvases: the key layout from `keyboard.js` uses the canvas width directly; a separate
    ruler keeps that code unchanged.
- Minimum page size targeted: 1024×640. Desktop mouse only (no touch editing).

### Header (52px)
| Element | Spec |
|---|---|
| Container | `background: var(--panel); border-bottom: 1px solid var(--line); padding: 0 16px; display: flex; align-items: center; gap: 14px; height: 52px` |
| Back link | `<a href="/">← Kembali</a>`, 14px, `color: var(--muted)`, no underline; hover `color: var(--text)`. Title attr: "Kembali ke halaman utama" |
| Song title | `<h1>`, 17px, weight 600, `letter-spacing: -0.2px`, `overflow: hidden; text-overflow: ellipsis; white-space: nowrap; min-width: 0` (shrinks first) |
| File chip | `<span class="file-chip">`: text "Asli" (original) or the version name. 12px, weight 500, `background: var(--bg); border: 1px solid var(--line); border-radius: 999px; padding: 2px 10px; color: var(--muted)`. For a version: `color: var(--text); border-color: var(--accent)`. Title attr: "File asli (tidak bisa ditimpa)" / "Versi: <nama>" |
| Unsaved dot | `<span class="dirty-dot">` 8×8px circle, `background: var(--dirty)`, right after the chip, `hidden` when clean. Title: "Ada perubahan yang belum disimpan" |
| Browser tab title | `"<judul> – Editor"`; with changes: `"● <judul> – Editor"` |

### Toolbar (48px, wraps)
Container: `background: var(--panel); border-bottom: 1px solid var(--line); padding: 8px 16px;
display: flex; align-items: center; gap: 6px; flex-wrap: wrap; row-gap: 6px`.
Separators: reuse `.sep` look (1px × 20px `var(--line)`, `margin: 0 6px`).

Tool button class `.tool` = the existing `.view-switch button` look with text colour raised:
`background: var(--bg); color: var(--text); border: 1px solid var(--line); padding: 6px 12px;
font-size: 13px; font-weight: 600; border-radius: 8px`. Hover: `border-color: var(--accent)`.
Focus-visible: `outline: 2px solid var(--accent); outline-offset: 1px`.

Order, left to right:

| # | Control | Label (Indonesian) | Title / tooltip | Style |
|---|---|---|---|---|
| 1 | Undo | `↶ Urungkan` | "Urungkan (Ctrl+Z)" | `.tool` |
| 2 | Redo | `↷ Ulangi` | "Ulangi (Ctrl+Y / Ctrl+Shift+Z)" | `.tool` |
| — | `.sep` | | | |
| 3 | Switch hand | `[blue sw] Kiri ↔ Kanan [green sw]` | "Tukar tangan not yang dipilih (H)" | `.tool`; swatches = `.hands-info .sw` (10×10px, radius 2px) blue `#5eb8ff` before, green `#5fd39a` after |
| 4 | Delete | `Hapus` | "Hapus not yang dipilih (Delete)" | `.tool`; hover `color: var(--err); border-color: var(--err)` (as `.job-delete`) |
| — | `.sep` | | | |
| 5 | Play/Pause | `▶ Putar` / `❚❚ Jeda` | "Putar dari garis waktu (Spasi)" | `.tool`, `min-width: 84px` so the width does not jump. While playing: `border-color: var(--accent)` |
| — | `.sep` | | | |
| 6 | Zoom | `−` `5.0 s` `+` | "Perkecil / perbesar (Ctrl + scroll)" | two `.tool` buttons 30px wide (`padding: 6px 0`), between them a 13px `var(--muted)` label, `min-width: 44px; text-align: center; font-variant-numeric: tabular-nums`. Label = seconds visible, 1 decimal |
| 7 | Selection count | `3 dipilih` | — | 13px `var(--muted)`, `margin-left: 8px`; empty text when nothing is selected (keep the space: `min-width: 80px`) |
| — | spacer | | | `margin-left: auto` on #8 |
| 8 | Shortcut help | `?` | "Pintasan keyboard" | `.tool`, 30px wide, opens popover (see below) |
| 9 | Save | `Simpan` | "Timpa versi ini (Ctrl+S)" | existing `.button.secondary` (outline accent), `padding: 6px 14px; font-size: 13px` |
| 10 | Save as | `Simpan sebagai…` | "Simpan sebagai versi baru; file asli tetap ada (Ctrl+Shift+S)" | existing primary `button` (accent fill, `#06121d` text), `padding: 7px 14px; font-size: 13px` |

- Why "Simpan sebagai…" is the primary (filled) button: it is the safe action and the only one
  available on the original; "Simpan" overwrites, so it is visually quieter.
- Ctrl+S / Ctrl+Shift+S are proposed additions (cheap, expected by users); Ctrl+S on the original
  opens "Simpan sebagai…" instead of doing nothing.

### Time ruler (left, 56px)
- Background `var(--panel)`, right border 1px `var(--line)` (drawn on the canvas or via CSS).
- The ruler shares the y-axis of the notes canvas: same `fallH`, same `pps` (px per second),
  same playhead time.
- Tick step: pick the smallest step from `[0.1, 0.2, 0.5, 1, 2, 5, 10, 15, 30, 60]` s whose
  spacing is ≥ 40px. Minor ticks: step/5 (step/2 for 0.2, 2, 15).
  - Major tick: 8px long from the right edge, 1px, `#8b90a0`.
  - Minor tick: 4px, 1px, `#2a2e38`.
  - Label at each major tick: 11px `system-ui`, `font-variant-numeric: tabular-nums`,
    `fill: #8b90a0`, right-aligned at x = 46, vertically centred on the tick.
  - Format: step < 1 s → `m:ss.s` (`0:12.5`); step ≥ 1 s → `m:ss` (`1:05`).
  - No labels below 0 s; the region below 0 s (when scrolled to the start) is just empty.
- Matching horizontal grid line on the notes canvas at each **major** tick: 1px `#15171d`, full
  width of the time area, drawn under the octave lines and notes.
  - Why: the preview has none, but the editor needs to read positions; `#15171d` is barely above
    the stage colour so the Synthesia look stays.
- Keyboard section of the ruler (bottom `kbH` px): `var(--panel)`, empty, except the **playhead
  pill** sitting on the playhead line: `background: var(--accent); color: #06121d`, 11px weight
  700, tabular-nums, text `m:ss.s` of the playhead time, rounded 4px, height 18px, padding 0 5px,
  centred vertically on the line (its centre at y = `fallH`), right-aligned at x = 52.

### Notes canvas: geometry
- **Keyboard range: always the full piano, A0 (21) to C8 (108), 52 white keys.**
  - Why (differs from the preview, which fits to the notes): while editing, notes move and get
    added; a fitted range would make the keyboard jump under the mouse, and a note could not be
    moved past the fitted edge. At 1024px wide minus the ruler, white keys are ~18px, black-note
    bars ~10px: still easy to click.
- Key layout, keyboard height (`kbH = clamp(60, ww*5.5, 110)`), key colours, C labels (`C1`..`C8`,
  shown when the key is wider than 14px) are exactly the preview's (`keyboard.js`).
- Time area height `fallH = h - kbH`. Default visible window **5 s** (preview: 3 s), zoom range
  **1–30 s**, factor 1.15 per wheel step or per `−`/`+` click.
  - Why longer than the preview: editing needs overview; the preview needs readable motion.
- Scroll: wheel moves the playhead (same direction as the preview: wheel down = back in time).
  The playhead time never goes below 0; it may go up to the song end + 2 s (room to paste at the end).

---

## 2. Canvas visuals

Draw order (back to front): stage fill → time grid → octave lines → original-position ghosts
(during a drag) → white-key notes → black-key notes → selection/hover outlines → resize handles →
paste flash → rubber band → glow + playhead → keyboard → drag label.

### Notes
| State | Look |
|---|---|
| Normal | Exactly the preview: fill light colour (white-key pitch) or dark colour (black-key pitch) of the hand; `pad = max(1, key.w*0.08)`; corner radius `min(4, key.w/4)`; 1px gap at the top. Notes partly below the keyboard line are clipped at `fallH` |
| Hovered (mouse over, not selected) | Normal fill + 1px inside stroke `rgba(255,255,255,0.55)` |
| Selected | Normal fill (hand colour stays) + **2px inside stroke `#ffffff`** + 1px outside stroke `#0b0c10` (separates neighbouring selected bars). Plus fill brightness: draw `rgba(255,255,255,0.12)` over the fill |
| Selected + hovered | Selected look; the hovered edge zone shows its handle (below) |
| During playback (sounding) | Normal look; the key lights (see Keyboard). No extra note effect, as in the preview |

- Contrast check: white 2px on `#2f7fc4`, `#2f9a68`, `#5eb8ff`, `#5fd39a` is clearly visible on all
  four; the hand colour stays readable inside the stroke even on 10px-wide black-key bars.
- Notes shorter than 3px on screen are drawn 3px tall (from the start edge upward) so they can be
  seen and clicked. Display only; the data is unchanged.

### Resize handles and hit zones
- Handle look: a bar `3px` tall, width = note bar width − 6px (min 4px), radius 1.5px,
  `#ffffff` at 0.9 opacity, inset 2px from the edge (top handle near the top edge = end,
  bottom handle near the bottom edge = start).
  - Shown on: the **hovered edge** of any note, and both edges of every selected note when the
    bar is ≥ 16px tall. Not shown on shorter bars (they would cover the colour).
- Hit zones per note (screen px, `hgt` = drawn bar height):
  | Bar height | Top edge zone (end) | Bottom edge zone (start) | Body (move) |
  |---|---|---|---|
  | ≥ 18px | `y0 − 3` … `y0 + 6` | `y1 − 6` … `y1 + 3` | the rest |
  | 8–17px | `y0 − 5` … `y0 + hgt/3` | `y1 − hgt/3` … `y1 + 5` | middle third |
  | < 8px | `y0 − 6` … `y0` (outside only) | `y1` … `y1 + 6` (outside only) | the whole bar |
  - Why: the edges always have ≥ 6px to grab, and a tiny note can still be moved by its body.
  - Horizontal extent of all zones: the key's width (not just the padded bar).
  - When zones of two notes overlap, the selected note wins, then the note drawn on top
    (black-key notes over white-key notes).

### Cursors
| Where / doing | CSS cursor |
|---|---|
| Empty time area | `default` |
| Note body | `grab` |
| Dragging notes (move) | `grabbing` |
| Note edge zone / resizing | `ns-resize` |
| Rubber-band selecting | `crosshair` |
| Over the keyboard | `pointer` |
| Ruler | `default` |

### Drag feedback (move and resize)
- Original positions of the dragged notes: 1px dashed outline `rgba(232,233,236,0.35)` (dash 3/3),
  same rounded rect, no fill. Hidden when the drag ends.
- The notes themselves are drawn at the new place, with the selected look.
- Move across pitch: the bars jump key to key (no in-between x); the target key of the note under
  the mouse lights on the keyboard with that note's hand colour.
- **Drag label** (canvas-drawn, follows the mouse, offset +14px x / −24px y, flipped to stay
  inside the canvas): `background: #1a1d24; border: 1px solid #2a2e38; radius 6px;
  padding 4px 8px; 12px text #e8e9ec, tabular-nums`.
  - Move: `E4 · 0:12.34` (pitch name + new start of the grabbed note) and, if more than one note,
    `  (+3 not)` in `#8b90a0`.
  - Resize end: `0:12.80 · 0.46 s` (new end + new length). Resize start: `0:12.34 · 0.46 s`.
  - Times in `m:ss.ss` (10 ms precision, as the data).
- A drag that would go below 0 s or outside A0..C8 stops at the limit (bars stop moving); no error.

### Rubber-band box
- Fill `rgba(94,184,255,0.12)`, stroke 1px `#5eb8ff` dashed (4/3), no radius.
- Notes touching the box get the selected look **live** while dragging (Shift held: added to the
  existing selection).
- Starts only after the mouse moved 3px, so a plain click on empty space just clears the
  selection.

### New and pasted notes
- They become the selection (selected look) and **flash once**: a `#ffffff` overlay on the bar,
  opacity 0.55 → 0 over 400 ms (ease-out).
  - Why: a paste at the playhead may land on top of existing notes; the flash shows what arrived.
- If the pasted notes are outside the visible window (cannot happen at the playhead, but can after
  a zoom), no scrolling; the toolbar count `N dipilih` confirms.

### Playhead and glow
- Same as the preview: 12px gradient glow `rgba(94,184,255,0)` → `rgba(94,184,255,0.35)` above the
  keyboard, and a 2px `#5eb8ff` line at `fallH`. The line is the playhead; it continues through
  the ruler as the pill (above).
- During playback the notes fall (time scrolls) exactly as in the preview.

### Keyboard highlights
| Situation | White key | Black key |
|---|---|---|
| Idle | `#e8e9ec` | `#16181d` |
| Note sounding during playback | hand light colour | hand dark colour (as preview) |
| Mouse over a key | `#d4d6db` | `#262a33` |
| Key pressed by click (held, min 150 ms) | `#5eb8ff` | `#2f7fc4` (accent, "you are playing", not a hand) |
| Target key while dragging a note | hand light colour of the dragged note | hand dark colour |

### Hover readout (footer, right side)
- When the mouse is over a note: `E4 · Kanan · 0:12.34 · 0.46 s` (pitch, hand, start, length),
  12px tabular-nums, `var(--muted)`, hand word coloured (`#5fd39a` Kanan / `#5eb8ff` Kiri).
- Otherwise the mouse position: `C5 · 0:13.10`. Empty when the mouse is outside the canvas.
  - Why in the footer and not a hover tooltip on the canvas: a tooltip would cover neighbouring
    notes while the user aims at them.

### Empty song
- Keyboard and grid drawn as usual (full range, so nothing changes once notes are added).
- Centred in the time area: two lines, 14px `var(--muted)`:
  "Belum ada not." / "Klik dua kali di area ini untuk menambah not."

---

## 3. Dialogs and states

### Dialog base (`<dialog class="dlg">`)
- `background: var(--panel); color: var(--text); border: 1px solid var(--line); border-radius: 12px;
  padding: 20px; width: min(420px, calc(100vw - 32px)); box-shadow: 0 8px 24px rgba(0,0,0,.4)`.
- `::backdrop { background: rgba(0,0,0,.55) }`.
- Title `h2` 16px (as main page). Body text 14px. Buttons in a row at the bottom right,
  `gap: 8px; margin-top: 18px`: cancel = `.button.secondary`, confirm = primary `button`.
- `Esc` = cancel, `Enter` = confirm. While a dialog is open, editor shortcuts are off.

### "Simpan sebagai…" dialog
```
Simpan sebagai versi baru
File asli tidak berubah.
[ edit 2                              ]
Huruf, angka, spasi, - dan _ · maks. 60 karakter
Nama "edit 1" sudah dipakai. Pilih nama lain.        (error line, only when needed)
                                   [Batal] [Simpan]
```
- Input: existing `input` style, `width: 100%; margin-top: 12px`, autofocus with the text selected.
  Default value: `edit N`, the first free N (from the versions list).
- Hint: 12px `var(--muted)`, `margin-top: 6px`.
- Error line: existing `.error` (`var(--err)`), 13px; the input gets `border-color: var(--err)`.
- Validation (live, on every keystroke; the confirm button is disabled while invalid):
  | Case | Message |
  |---|---|
  | empty / only spaces | `Nama tidak boleh kosong.` |
  | other characters | `Hanya huruf, angka, spasi, - dan _.` |
  | > 60 characters | `Maksimal 60 karakter.` |
  | name in the versions list (case-insensitive, trimmed) | `Nama "<nama>" sudah dipakai. Pilih nama lain.` |
  | server 409 (race) | same as above |
  | other server error | `Gagal menyimpan: <pesan server>` (button enabled again) |
- While saving: confirm button text `Menyimpan…`, both buttons disabled, input read-only.
- After success: dialog closes, URL becomes `?job=<id>&version=<nama>` (`history.replaceState`),
  file chip shows the name (version style), dirty dot hidden, toast (below). Undo history is kept.

### "Simpan" (overwrite a version)
- Native `confirm()`, like the main page's delete:
  `Timpa versi "<nama>" dengan hasil edit sekarang?\nFile asli tidak ikut berubah.`
  - Why native: same pattern as "Hapus" on the main page, one line of code, and it is a rare,
    simple yes/no.
- While saving: `Simpan` text `Menyimpan…`, disabled. Success: toast. Failure: error toast.

### Leaving with unsaved changes
- Browser-native `beforeunload` prompt (its text cannot be styled or changed; that is fine). It
  covers the back link, closing the tab and reloads.

### Loading
- Toolbar buttons all disabled; header shows the title once known (else `Memuat…`).
- Stage: centred block, `Memuat not…` 14px `var(--muted)` above an indeterminate `.bar`
  (reuse `.bar.indeterminate`, width 200px).

### Error (job / version cannot be opened)
- Stage replaced by a centred card: `background: var(--panel); border: 1px solid var(--line);
  border-radius: 12px; padding: 20px; max-width: 420px`.
  - Title (16px, 600): `Tidak bisa membuka lagu`
  - Message (14px `var(--muted)`):
    | Case | Message |
    |---|---|
    | no `?job=` in the URL | `Tidak ada lagu yang dipilih.` |
    | 404 job | `Job tidak ditemukan. Mungkin sudah dihapus.` |
    | 404 version | `Versi "<nama>" tidak ditemukan.` (+ link button `Buka file asli` → same job without version) |
    | job not done | `Transkripsi belum selesai. Coba lagi setelah selesai.` |
    | other / network | `Gagal memuat: <pesan>` |
  - Buttons: `a.button` `← Kembali ke halaman utama`, and `.button.secondary` `Coba lagi`
    (reload) for network/other errors.
- Toolbar stays visible but disabled (keeps the page frame stable).

### Toast
- Fixed, `bottom: 44px` (above the footer), centred. `background: var(--panel); border: 1px solid
  var(--ok); border-radius: 8px; padding: 10px 16px; font-size: 14px; box-shadow: 0 8px 24px
  rgba(0,0,0,.4)`. Fade in/out 150 ms, visible 2.5 s. One at a time (a new one replaces the old).
- Success: `✓` in `var(--ok)` + `Tersimpan sebagai "edit 2"` / `Versi "edit 2" disimpan`.
- Error variant: `border-color: var(--err)`, `!` in `var(--err)`, visible 5 s,
  e.g. `Gagal menyimpan: …`, `Gagal memutar suara.`
- `role="status"` (`aria-live="polite"`).

### Shortcut help
- **Footer line (left)**, 12px `var(--muted)`, single line, ellipsis:
  `Klik = pilih · Shift+klik = tambah · Seret kosong = kotak pilih · Seret tepi = panjang · Seret not = geser · Klik 2× = not baru · Spasi = putar`
- **`?` popover** (full list): reuse the `.more .menu` look (panel, line border, radius 8px,
  shadow), anchored under the `?` button, right-aligned, `width: 320px; padding: 10px 12px`.
  Two-column table, 13px; keys in `<kbd>`: `background: var(--bg); border: 1px solid var(--line);
  border-radius: 4px; padding: 0 5px; font: 12px system-ui`.
  | Tombol | Aksi |
  |---|---|
  | Klik / Shift+klik | Pilih / tambah ke pilihan |
  | Seret di area kosong | Kotak pilih |
  | Ctrl+A | Pilih semua |
  | Seret tepi atas / bawah | Ubah akhir / awal not |
  | Seret not | Geser nada dan waktu |
  | ← → | Geser 1 nada |
  | ↑ ↓ (Shift) | Geser 10 ms (100 ms) |
  | Klik dua kali | Not baru |
  | Ctrl+C / X / V | Salin / potong / tempel di garis waktu |
  | Delete | Hapus |
  | H | Tukar tangan kiri ↔ kanan |
  | Ctrl+Z / Ctrl+Y | Urungkan / ulangi |
  | Spasi | Putar / jeda |
  | Scroll / Ctrl+scroll | Maju-mundur / zoom |
  | Ctrl+S / Ctrl+Shift+S | Simpan / simpan sebagai |
  Closes on `Esc`, on a click outside, or on `?` again.

### Footer (28px)
`background: var(--panel); border-top: 1px solid var(--line); padding: 0 16px; display: flex;
align-items: center; gap: 16px`. Left: shortcut line (`flex: 1; min-width: 0`). Right: hover
readout (`white-space: nowrap`).

---

## 4. Main page additions

### "Upload MIDI" button
- Place: in the form's `.row`, after `Transkripsi`:
  `[ https://www.youtube.com/watch?v=...        ] [Transkripsi] [Upload MIDI]`
- Element: `<label class="button secondary upload">Upload MIDI<input type="file" accept=".mid,.midi,audio/midi" hidden></label>`
  (a label, so the URL field's `required` does not block it). Look = existing `.button.secondary`
  (outline accent, `padding: 9px 16px`). Title: "Buka file .mid dari komputer untuk diedit".
- States:
  | State | Look / text |
  |---|---|
  | Idle | `Upload MIDI` |
  | Uploading | `Mengunggah…`, `opacity: 0.6; pointer-events: none` |
  | Error | message in the existing `#form-error` line, button back to idle |
  | Success | button idle; the new job appears at the top of Riwayat and is selected (preview opens) |
- Error messages:
  | Case | Message |
  |---|---|
  | extension not `.mid`/`.midi` (client) | `Pilih file .mid atau .midi.` |
  | > 5 MB (client and 413) | `File terlalu besar (maks. 5 MB).` |
  | server 400 | the server's Indonesian message as is (e.g. "Bukan file MIDI." / "File tidak berisi not.") |
  | network | `Gagal mengunggah: <pesan>` |
- Narrow widths (< 600px): `.row` gets `flex-wrap: wrap`; the URL input takes `flex-basis: 100%`,
  the two buttons share the second line.

### "Edit" on a finished job card
- In `.job-top`, between the status and `Hapus`: `<a class="job-edit" href="/editor.html?job=<id>">Edit</a>`.
  Only for `status === "done"`.
- Style: `background: transparent; color: var(--accent); border: 1px solid var(--line);
  border-radius: 8px; padding: 2px 10px; font-size: 12px; font-weight: 500; text-decoration: none`;
  hover `border-color: var(--accent)`. Same size as `Hapus` so the row stays aligned.
- It is a link (middle-click opens a new tab). Its click must not also select the card
  (`stopPropagation`).
- Recommended extra: an `a.button.secondary` `Edit` in the preview's `.downloads`, before
  `Unduh .mid`, pointing at the same URL. Why: the preview is where the user looks at the song and
  decides to fix it.

### Saved versions on a job card
Shown under `.job-sub` only when the job has at least one version.
```
Lagu ABC                                       Selesai  [Edit] [Hapus]
3:12 · 1520 not
─────────────────────────────────────────────────────────────────────
Versi editan (3)
  edit 2          20 Des 14:32 · 1498 not                 Unduh  Edit
  tanpa intro     20 Des 13:05 · 1402 not                 Unduh  Edit
  + 1 lainnya
```
| Part | Spec |
|---|---|
| Block | `.job-versions`: `margin-top: 8px; padding-top: 6px; border-top: 1px solid var(--line)` |
| Heading | `Versi editan (N)`, 12px `var(--muted)`, `margin-bottom: 2px` |
| Row | `display: flex; align-items: center; gap: 10px; font-size: 13px; padding: 3px 0` |
| Name | `color: var(--text); font-weight: 500; flex: 0 1 auto; min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap` |
| Meta | `<saved time> · <n> not`, `var(--muted)`, `flex: 1`, nowrap. Time with `toLocaleString("id-ID", {day:"numeric", month:"short", hour:"2-digit", minute:"2-digit"})` |
| Actions | two text links, 12px weight 500 `var(--accent)`, no border, `padding: 2px 4px`, hover underline: `Unduh` (`download` attribute, `/api/jobs/<id>/versions/<name>/midi?download=1`) and `Edit` (`/editor.html?job=<id>&version=<name>`) |
| Order / limit | newest first; show 3; more → a `+ N lainnya` text button (12px `var(--muted)`, transparent) that expands the rest in place |
- All clicks inside the block must not select/deselect the card (`stopPropagation`).

### Uploaded job card
| Part | Transcribed job | Uploaded job |
|---|---|---|
| Badge | — | `<span class="badge">Upload</span>` before the title: 11px weight 600, `color: var(--muted); border: 1px solid var(--line); border-radius: 4px; padding: 1px 6px; margin-right: 8px`, `flex: none` |
| Title | video title | file name without `.mid` |
| `.job-sub` | `3:12 · 1520 not` | `3:12 · 1520 not · dari file` |
| Retry button | when failed with audio | never |
| Preview meta | `… · buka video` | `… · file: <nama>.mid` (no link) |
| Preview "Transkripsi ulang" | shown (maybe disabled) | **hidden** (not disabled): it can never apply, a disabled button would suggest it might |
| "Lainnya" menu items | 1 track, Asli | only the items whose files exist (engineer: see open decisions) |
| Edit, versions | yes | yes, identical |

---

## 5. Disabled states (editor)
Disabled look: existing `button:disabled` (`opacity: 0.6; cursor: default`), hover effects off,
`title` explains why.

| Control | Disabled when | Title when disabled |
|---|---|---|
| Urungkan | undo stack empty, or loading/error | "Tidak ada yang bisa diurungkan" |
| Ulangi | redo stack empty, or loading/error | "Tidak ada yang bisa diulangi" |
| Kiri ↔ Kanan | no selection | "Pilih not dulu" |
| Hapus | no selection | "Pilih not dulu" |
| Putar | loading/error, or the song has 0 notes | "Tidak ada not untuk diputar" |
| − / + zoom | at 1 s / 30 s | — |
| Simpan | the original is open (`Asli`) | "File asli tidak bisa ditimpa. Pakai Simpan sebagai…" |
| Simpan | a version is open but nothing changed | "Belum ada perubahan" |
| Simpan sebagai… | loading/error only (allowed with no changes: duplicating is valid) | — |
| All | while a save request runs | — |

Shortcuts follow the same rules (a disabled action's key does nothing). `Ctrl+S` on the original
opens "Simpan sebagai…".

---

## 6. Responsiveness
- Desktop first; target 1024–1920px wide.
- Toolbar: `flex-wrap: wrap` — at ~< 1000px the right group (`?`, Simpan, Simpan sebagai…) drops to
  a second line, still right-aligned (`margin-left: auto`). The toolbar grows to ~88px; the stage
  takes the rest (grid `1fr`).
- Header: the title ellipsizes first; back link, chip and dot never shrink.
- < 760px: footer shortcut line hidden (the `?` popover stays); hover readout takes the footer.
  Ruler narrows to 44px, labels 10px.
- Keys get narrow below ~900px (white key < 16px); still usable, Ctrl+scroll zoom helps with time
  only. Not optimised for phones; no touch editing (out of scope).
- Main page: only the `.row` wrap rule above is new; job card rows wrap naturally
  (`.job-versions` row meta ellipsizes before the actions).

---

## Files
| File | Status |
|---|---|
| `docs/design/midi-editor.md` | new (this spec) |
| `frontend/editor.html`, `frontend/editor.js`, `frontend/editor.css` (or `style.css` section), `frontend/keyboard.js`, `frontend/index.html`, `frontend/app.js`, `frontend/style.css` | to be built/changed by the engineer from this spec |

No code or assets were changed by the designer.

## Open decisions for the manager
1. **Full 88-key keyboard in the editor** (this spec) instead of the preview's fitted range.
   Recommended for stable positions while editing; costs smaller keys on narrow screens.
2. **Saving a song with 0 notes**: recommend disabling both save buttons with the title
   "Tidak ada not untuk disimpan" (an empty MIDI is useless and the backend may reject it).
3. **Versions in the job list**: the card needs name, time and note count per version. Recommend
   the job list (`GET /api/jobs`) include `versions` per job, instead of one extra request per card.
4. **"Lainnya" menu for uploads**: does an upload have `single` / `sound` variants? If not, hide
   the menu items (or the whole menu) for uploads.
5. **Proposed extras** not in the plan: Ctrl+S / Ctrl+Shift+S, Edit button in the preview.
   Both cheap; drop if unwanted.
6. **Switching file inside the editor** (a version picker on the file chip) is not designed;
   versions are opened from the main page. Can be added later on the chip.
