const $ = (id) => document.getElementById(id);
const STATUS = {
  queued: "Menunggu antrean",
  downloading: "Mengunduh audio",
  transcribing: "Transkripsi",
  reading_video: "Membaca video",
  done: "Selesai",
  error: "Gagal",
};
const ACTIVE = new Set(["queued", "downloading", "transcribing", "reading_video"]);

// The player plays the sound version (notes as long as they sound: the player ignores the
// sustain pedal), the views show key-press durations. Not linked with addVisualizer(): on
// every start that copies the player's sequence into the visualizer. Start times are the
// same in both files, so the highlight still matches.
$("player").addEventListener("note", (e) => $("visualizer").redraw(e.detail.note));
$("player").addEventListener("stop", () => $("visualizer").clearActiveNotes());

const falling = new FallingNotes($("falling"), $("player"));

document.querySelector(".view-switch").addEventListener("click", (e) => {
  const btn = e.target.closest("button[data-view]");
  if (!btn) return;
  const view = btn.dataset.view;
  document.querySelectorAll(".view-switch button").forEach((b) => b.classList.toggle("active", b === btn));
  $("falling").hidden = view !== "falling";
  document.querySelector(".roll").hidden = view !== "roll";
  falling.visible = view === "falling";
  localStorage.setItem("view", view);
});
const savedView = localStorage.getItem("view");
if (savedView) document.querySelector(`.view-switch button[data-view="${savedView}"]`)?.click();

let jobs = [];
let selectedId = null;
let pollTimer = null;
// Which MIDI version the views show: keys (2 hands), single (1 track) or sound (model output).
// The player always plays the sound version (it ignores the sustain pedal, so the
// key-press versions would sound choppy).
let variant = localStorage.getItem("variant") || "keys";

function showVariant() {
  document.querySelectorAll(".variant-switch button").forEach((b) =>
    b.classList.toggle("active", b.dataset.variant === variant));
  document.querySelector(".roll").classList.toggle("mono", variant !== "keys");
  const job = jobs.find((j) => j.id === selectedId);
  if (!job || !job.midi_url) return;
  document.querySelector('.variant-switch [data-variant="sound"]').hidden = job.source === "upload";
  const shown = job.source === "upload" && variant === "sound" ? "keys" : variant; // an upload has no model output
  const src = shown === "keys" ? job.midi_url : `${job.midi_url}?variant=${shown}`;
  $("visualizer").src = src;
  falling.setSource(src);
}

document.querySelector(".variant-switch").addEventListener("click", (e) => {
  const btn = e.target.closest("button[data-variant]");
  if (!btn || btn.dataset.variant === variant) return;
  variant = btn.dataset.variant;
  localStorage.setItem("variant", variant);
  showVariant();
});
showVariant(); // mark the saved choice

// "90", "1:30", "1:02:03" -> seconds; "" -> null; invalid -> NaN
function parseTime(text) {
  const t = text.trim();
  if (!t) return null;
  if (!/^\d+(:\d{1,2}){0,2}(\.\d+)?$/.test(t)) return NaN;
  return t.split(":").reduce((acc, part) => acc * 60 + parseFloat(part), 0);
}

function fmtTime(s) {
  if (s == null) return "";
  s = Math.round(s);
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

function escapeHtml(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
}

async function api(path, opts) {
  const res = await fetch(path, opts);
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(body.detail?.[0]?.msg || body.detail || res.statusText);
  return body;
}

function statusText(job) {
  if (job.status === "queued" && job.queue_position > 0) return `Antrean ke-${job.queue_position + 1}`;
  if (job.status === "downloading" && job.progress > 0) return `${STATUS.downloading} ${Math.round(job.progress * 100)}%`;
  if (job.status === "reading_video" && job.progress > 0 && job.progress < 1) return `Mengunduh video ${Math.round(job.progress * 100)}%`;
  return STATUS[job.status] || job.status;
}

const expandedVersions = new Set(); // job ids whose whole version list is shown

function fmtSaved(epoch) {
  return new Date(epoch * 1000).toLocaleString("id-ID", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
}

function versionsHtml(j) {
  const vs = j.versions || [];
  if (!vs.length) return "";
  const open = expandedVersions.has(j.id);
  const shown = open ? vs : vs.slice(0, 3);
  const rows = shown.map((v) => {
    const q = encodeURIComponent(v.name);
    return `<div class="ver-row">
      <span class="ver-name" title="${escapeHtml(v.name)}">${escapeHtml(v.name)}</span>
      <span class="ver-meta">${escapeHtml(fmtSaved(v.saved))} · ${v.notes} not</span>
      <a href="/api/jobs/${j.id}/versions/${q}/midi?download=1" download>Unduh</a>
      <a href="/editor.html?job=${j.id}&version=${q}">Edit</a>
    </div>`;
  }).join("");
  const more = vs.length > 3 && !open
    ? `<button type="button" class="ver-more" data-more="${j.id}">+ ${vs.length - 3} lainnya</button>` : "";
  return `<div class="job-versions"><h3>Versi editan (${vs.length})</h3>${rows}${more}</div>`;
}

function renderJobs() {
  const ul = $("jobs");
  if (!jobs.length) {
    ul.innerHTML = '<li class="muted empty">Belum ada.</li>';
    return;
  }
  ul.innerHTML = jobs.map((j) => {
    const sub = [];
    if (j.duration_s) sub.push(fmtTime(j.duration_s));
    if (j.start_s || j.end_s) sub.push(`potong ${fmtTime(j.start_s || 0)}–${j.end_s ? fmtTime(j.end_s) : "akhir"}`);
    if (j.use_video === false) sub.push("tanpa video");
    if (j.note_count != null) sub.push(`${j.note_count} not`);
    if (j.source === "upload") sub.push("dari file");
    if (j.error) sub.push(j.error);
    let bar = "";
    // failed jobs whose audio was kept can be retried without downloading
    const retry = j.status === "error" && j.can_retranscribe
      ? `<button type="button" class="job-rerun" data-rerun="${j.id}">Transkripsi ulang</button>` : "";
    if (ACTIVE.has(j.status)) {
      const indeterminate = !["downloading", "reading_video"].includes(j.status) || !j.progress || j.progress >= 1;
      bar = `<div class="bar${indeterminate ? " indeterminate" : ""}"><div style="width:${Math.round(j.progress * 100)}%"></div></div>`;
    }
    return `<li class="${j.status}${j.id === selectedId ? " selected" : ""}" data-id="${j.id}">
      <div class="job-top">
        <span class="job-title-wrap">${j.source === "upload" ? '<span class="badge">Upload</span>' : ""}<span class="job-title">${escapeHtml(j.title || j.url)}</span></span>
        <span class="job-status ${j.status}">${escapeHtml(statusText(j))}</span>
        ${j.status === "done" ? `<a class="job-edit" href="/editor.html?job=${j.id}" title="Edit not">Edit</a>` : ""}
        ${ACTIVE.has(j.status) ? "" : `<button type="button" class="job-delete" data-delete="${j.id}" title="Hapus dari riwayat, beserta file MIDI, audio dan videonya">Hapus</button>`}
      </div>
      ${sub.length ? `<div class="job-sub">${escapeHtml(sub.join(" · "))}</div>` : ""}
      ${bar}${retry}${j.status === "done" ? versionsHtml(j) : ""}
    </li>`;
  }).join("");
  updateRerunButton();
}

// "Kanan 812 · Kiri 688 · Tangan: warna video · Durasi: video untuk 1320 dari 1500 not"
function renderHandsInfo(job) {
  const el = $("hands-info");
  if (job.right_count == null) {
    el.hidden = true;
    return;
  }
  const total = (job.right_count || 0) + (job.left_count || 0);
  const handSrc = job.hand_source === "video" ? "warna video" : job.hand_source === "tracks" ? "track file" : "aturan";
  if (job.source === "upload") {
    el.innerHTML = `<span><i class="sw right"></i>Kanan ${job.right_count}</span>
      <span><i class="sw left"></i>Kiri ${job.left_count}</span><span>Tangan: ${handSrc}</span>`;
    el.title = job.hand_message || "";
    el.hidden = false;
    return;
  }
  const dur = job.video_duration_notes
    ? `video untuk ${job.video_duration_notes} dari ${total} not, sisanya aturan pedal`
    : "aturan pedal";
  el.innerHTML = `<span><i class="sw right"></i>Kanan ${job.right_count}</span>
    <span><i class="sw left"></i>Kiri ${job.left_count}</span>
    <span>Tangan: ${handSrc}</span><span>Durasi: ${escapeHtml(dur)}</span>`;
  el.title = job.hand_message || "";
  el.hidden = false;
}

// Close the "Lainnya" menu after a choice or a click elsewhere.
document.addEventListener("click", (e) => {
  const more = document.querySelector(".more");
  if (more.open && (!more.contains(e.target) || e.target.closest(".menu a"))) more.open = false;
});

function updateRerunButton() {
  const job = jobs.find((j) => j.id === selectedId);
  if (job && job.status === "done") renderHandsInfo(job); // old jobs get hand info on first open
  const btn = $("rerun");
  btn.hidden = !!job && job.source === "upload"; // it can never apply: there is no audio
  const busy = job && ACTIVE.has(job.status);
  btn.disabled = !job || busy || !job.can_retranscribe;
  btn.textContent = busy ? "Sedang ditranskripsi…" : "Transkripsi ulang";
  btn.title = job && !job.can_retranscribe && !busy
    ? "Audio job ini tidak disimpan (dibuat sebelum fitur ini); perlu diunduh ulang."
    : "Transkripsi MIDI lagi dari audio yang sudah diunduh, tanpa mengunduh ulang.";
}

async function retranscribe(id) {
  try {
    await api(`/api/jobs/${id}/retranscribe`, { method: "POST" });
    selectedId = id;
    await refresh();
  } catch (e) {
    alert(e.message);
  }
}

function select(job) {
  selectedId = job.id;
  $("preview").hidden = false;
  $("preview-title").textContent = job.title || job.url;
  const meta = [];
  if (job.note_count != null) meta.push(`${job.note_count} not`);
  if (job.source === "upload") meta.push(`file: ${escapeHtml(job.title || "")}.mid`);
  else meta.push(`<a href="${escapeHtml(job.url)}" target="_blank" rel="noopener">buka video</a>`);
  $("edit").href = `/editor.html?job=${job.id}`;
  $("preview-meta").innerHTML = meta.join(" · ");
  $("download").href = `${job.midi_url}?download=true`;
  $("download").setAttribute("download", job.download_name);
  $("download-single").href = `${job.midi_url}?variant=single&download=true`;
  $("download-single").setAttribute("download", job.download_name.replace(/\.mid$/, " (1 track).mid"));
  $("download-sound").hidden = job.source === "upload";
  $("download-sound").href = `${job.midi_url}?variant=sound&download=true`;
  $("download-sound").setAttribute("download", job.download_name.replace(/\.mid$/, " (asli).mid"));
  renderHandsInfo(job);
  $("player").src = `${job.midi_url}?variant=sound`;
  showVariant();
  renderJobs();
}

async function deleteJob(id) {
  const job = jobs.find((j) => j.id === id);
  if (!job) return;
  if (!confirm(`Hapus "${job.title || job.url}" dari riwayat?\nFile MIDI, audio dan videonya ikut dihapus dan tidak bisa dikembalikan.`)) return;
  try {
    await api(`/api/jobs/${id}`, { method: "DELETE" });
  } catch (e) {
    alert(e.message);
    return;
  }
  if (selectedId === id) {
    selectedId = null;
    $("player").stop();
    $("preview").hidden = true;
  }
  await refresh();
}

async function refresh() {
  try {
    const before = new Map(jobs.map((j) => [j.id, j.status]));
    jobs = await api("/api/jobs");
    renderJobs();
    // Show a job's result as soon as it finishes, if the user was waiting on it.
    const justDone = jobs.find((j) => j.status === "done" && before.has(j.id) && before.get(j.id) !== "done");
    if (justDone && (!selectedId || ACTIVE.has(before.get(selectedId)) || selectedId === justDone.id)) {
      select(justDone);
    }
  } catch (e) {
    console.error(e);
  }
  clearTimeout(pollTimer);
  pollTimer = setTimeout(refresh, jobs.some((j) => ACTIVE.has(j.status)) ? 1000 : 5000);
}

$("rerun").addEventListener("click", () => selectedId && retranscribe(selectedId));

$("jobs").addEventListener("click", (e) => {
  const moreBtn = e.target.closest("button[data-more]");
  if (moreBtn) {
    expandedVersions.add(moreBtn.dataset.more);
    return renderJobs();
  }
  if (e.target.closest(".job-edit, .job-versions")) return; // links and the version list do not select the card
  const rerunBtn = e.target.closest("button[data-rerun]");
  if (rerunBtn) return retranscribe(rerunBtn.dataset.rerun);
  const deleteBtn = e.target.closest("button[data-delete]");
  if (deleteBtn) return deleteJob(deleteBtn.dataset.delete);
  const li = e.target.closest("li[data-id]");
  const job = li && jobs.find((j) => j.id === li.dataset.id);
  if (job && job.status === "done") select(job);
});

$("form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const err = $("form-error");
  err.hidden = true;
  const start_s = parseTime($("start").value);
  const end_s = parseTime($("end").value);
  if (Number.isNaN(start_s) || Number.isNaN(end_s)) {
    err.textContent = "Format waktu tidak valid. Contoh: 90 atau 1:30.";
    err.hidden = false;
    return;
  }
  $("submit").disabled = true;
  try {
    const job = await api("/api/jobs", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url: $("url").value, start_s, end_s, use_video: $("use-video").checked }),
    });
    selectedId = job.id;
    $("url").value = "";
    await refresh();
  } catch (e2) {
    err.textContent = e2.message;
    err.hidden = false;
  } finally {
    $("submit").disabled = false;
  }
});

$("upload").addEventListener("change", async (e) => {
  const file = e.target.files[0];
  e.target.value = "";
  if (!file) return;
  const err = $("form-error");
  err.hidden = true;
  const fail = (msg) => { err.textContent = msg; err.hidden = false; };
  if (!/\.midi?$/i.test(file.name)) return fail("Pilih file .mid atau .midi.");
  if (file.size > 5 * 1024 * 1024) return fail("File terlalu besar (maks. 5 MB).");
  $("upload-label").classList.add("busy");
  $("upload-text").textContent = "Mengunggah…";
  try {
    const res = await fetch("/api/uploads", {
      method: "POST",
      headers: { "Content-Type": "audio/midi", "X-Filename": encodeURIComponent(file.name) },
      body: file,
    });
    const body = await res.json().catch(() => ({}));
    if (!res.ok) {
      fail(res.status === 413 ? "File terlalu besar (maks. 5 MB)." : body.detail?.[0]?.msg || body.detail || res.statusText);
      return;
    }
    selectedId = body.id;
    await refresh();
    const job = jobs.find((j) => j.id === body.id);
    if (job) select(job);
  } catch (e2) {
    fail(`Gagal mengunggah: ${e2.message}`);
  } finally {
    $("upload-label").classList.remove("busy");
    $("upload-text").textContent = "Upload MIDI";
  }
});

// remember the last choice: most links in a row are the same kind of video
const useVideo = $("use-video");
useVideo.checked = localStorage.getItem("useVideo") !== "0";
useVideo.addEventListener("change", () => localStorage.setItem("useVideo", useVideo.checked ? "1" : "0"));

refresh().then(() => {
  const firstDone = jobs.find((j) => j.status === "done");
  if (firstDone) select(firstDone);
});
