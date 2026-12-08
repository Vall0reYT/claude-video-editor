"use strict";
// Monteur claudecut — interface (aucune dépendance).

const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];

const S = {
  info: null, projects: [], slug: null, project: null,
  segments: [], rms: [], montage: null, montageName: null,
  markIn: null, markOut: null, job: null, seq: null, saveTimer: null,
};

// ---------- utilitaires ----------
function tc(t, ms = false) {
  if (t == null || isNaN(t)) return "–";
  t = Math.max(0, t);
  const h = Math.floor(t / 3600), m = Math.floor(t % 3600 / 60), s = Math.floor(t % 60);
  let out = `${h}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
  if (ms) out += "," + String(Math.floor((t % 1) * 10));
  return out;
}
function dur(t) {
  t = Math.round(t || 0);
  const h = Math.floor(t / 3600), m = Math.floor(t % 3600 / 60), s = t % 60;
  if (h) return `${h} h ${String(m).padStart(2, "0")}`;
  return m ? `${m} min ${String(s).padStart(2, "0")}` : `${s} s`;
}
async function api(path, opts = {}) {
  const o = { ...opts };
  if (o.json !== undefined) {
    o.body = JSON.stringify(o.json);
    o.headers = { "Content-Type": "application/json" };
    delete o.json;
  }
  const r = await fetch(path, o);
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.error || `Erreur ${r.status}`);
  return data;
}
let toastTimer;
function toast(msg, err = false) {
  const t = $("#toast");
  t.textContent = msg;
  t.classList.toggle("err", err);
  t.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (t.hidden = true), err ? 9000 : 3500);
}
function segRadio(id) {
  const el = $(id);
  el.addEventListener("click", e => {
    const b = e.target.closest("button");
    if (!b) return;
    $$("button", el).forEach(x => x.setAttribute("aria-checked", x === b));
    el.dispatchEvent(new Event("change"));
  });
  return () => $("button[aria-checked=true]", el).dataset.v;
}
const getMode = segRadio("#opt-mode");
const getStyle = segRadio("#opt-style");

// ---------- projets ----------
async function loadProjects(selectSlug) {
  S.projects = await api("/api/projects");
  const sel = $("#project-select");
  sel.innerHTML = S.projects.map(p => `<option value="${p.slug}">${escapeHtml(p.name)}</option>`).join("");
  if (!S.projects.length) return showView("empty");
  const slug = selectSlug || localStorage.getItem("cc.project") || S.projects[0].slug;
  sel.value = S.projects.some(p => p.slug === slug) ? slug : S.projects[0].slug;
  await openProject(sel.value);
}
function escapeHtml(s) {
  return String(s).replace(/[&<>"]/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
}
function showView(v) {
  $("#view-empty").hidden = v !== "empty";
  $("#view-import").hidden = v !== "import";
  $("#view-editor").hidden = v !== "editor";
}
async function createProject(name) {
  const { slug } = await api("/api/projects", { method: "POST", json: { name } });
  await loadProjects(slug);
}
async function openProject(slug) {
  S.slug = slug;
  try { localStorage.setItem("cc.project", slug); } catch (e) { /* stockage indisponible */ }
  S.project = await api(`/api/projects/${slug}`);
  if (!S.project.source) return showView("import");
  showView("editor");
  const video = $("#video");
  video.src = `/api/projects/${slug}/media`;
  $("#source-name").textContent = S.project.source.split(/[\\/]/).pop()
    + (S.project.info ? ` — ${dur(S.project.info.duration)}` : "");
  $("#tc-dur").textContent = tc(S.project.info?.duration);
  await refreshAnalysis();
  await refreshMontages();
  const running = (S.project.jobs || [])[0];
  if (running) followJob(running);
}
async function refreshAnalysis() {
  const p = S.project = await api(`/api/projects/${S.slug}`);
  $("#chk-loud").classList.toggle("ok", p.analysis.loudness);
  $("#chk-trans").classList.toggle("ok", p.analysis.transcript);
  $("#btn-analyze").textContent = p.analysis.loudness ? "Relancer l'analyse" : "Analyser la vidéo";
  $("#opt-transcribe").checked = !p.analysis.transcript;
  if (S.info && !S.info.transcription) {
    $("#opt-transcribe").checked = false;
    $("#opt-transcribe").disabled = true;
    $("#opt-transcribe").parentElement.title = "Installez faster-whisper : pip install faster-whisper";
  }
  $("#btn-auto").disabled = !p.analysis.loudness;
  if (p.analysis.loudness) S.rms = (await api(`/api/projects/${S.slug}/loudness`)).rms;
  if (p.analysis.transcript) S.segments = (await api(`/api/projects/${S.slug}/transcript`)).segments;
  else S.segments = [];
  $("#m-captions").disabled = !p.analysis.transcript;
  $("#opt-captions").disabled = !p.analysis.transcript;
  $("#m-captions-help").textContent = p.analysis.transcript ? "" : "(nécessite la transcription)";
  drawAll();
}
async function refreshMontages(select) {
  const p = await api(`/api/projects/${S.slug}`);
  S.project.montages = p.montages;
  const sel = $("#montage-select");
  sel.innerHTML = p.montages.map(m => `<option>${m.name}</option>`).join("")
    || `<option value="">Aucun montage</option>`;
  const name = select || (p.montages.some(m => m.name === S.montageName) ? S.montageName : p.montages[0]?.name);
  if (name) { sel.value = name; await openMontage(name); }
  else { S.montage = null; S.montageName = null; renderClips(); }
}
async function openMontage(name) {
  S.montageName = name;
  S.montage = await api(`/api/projects/${S.slug}/montages/${name}`);
  fillSettings();
  renderClips();
  showResult();
}

// ---------- import ----------
function uploadFile(file) {
  const bar = $("#upload-progress");
  bar.hidden = false;
  const xhr = new XMLHttpRequest();
  xhr.open("POST", `/api/projects/${S.slug}/upload?filename=${encodeURIComponent(file.name)}`);
  xhr.upload.onprogress = e => { if (e.lengthComputable) $("div", bar).style.width = (e.loaded / e.total * 100) + "%"; };
  xhr.onload = async () => {
    bar.hidden = true;
    if (xhr.status >= 300) return toast(JSON.parse(xhr.responseText || "{}").error || "Échec de l'envoi", true);
    toast("Vidéo ajoutée. Lancez l'analyse pour commencer.");
    await openProject(S.slug);
  };
  xhr.onerror = () => { bar.hidden = true; toast("Échec de l'envoi.", true); };
  xhr.send(file);
}

// ---------- tâches ----------
const JOB_TITLES = { analyze: "Analyse", auto: "Montage automatique", render: "Export" };
function followJob(job) {
  S.job = job;
  $("#jobbar").hidden = false;
  $("#job-title").textContent = JOB_TITLES[job.kind] || "Tâche";
  setBusy(true);
  const tick = async () => {
    let j;
    try { j = await api(`/api/jobs/${job.id}`); } catch (e) { return setTimeout(tick, 1500); }
    $("#job-msg").textContent = j.message || "";
    $("#job-progress").style.width = (j.progress * 100).toFixed(1) + "%";
    $("#topstatus").textContent = j.status === "running" ? `${JOB_TITLES[j.kind]} : ${Math.round(j.progress * 100)} %` : "";
    if (j.status === "running") return setTimeout(tick, 700);
    $("#jobbar").hidden = true;
    S.job = null;
    setBusy(false);
    if (j.status === "error") return toast(j.error, true);
    if (j.status === "cancelled") return toast("Tâche annulée.");
    onJobDone(j);
  };
  tick();
}
function setBusy(b) {
  ["#btn-analyze", "#btn-auto", "#btn-preview", "#btn-render"].forEach(s => ($(s).disabled = b));
  if (!b && S.project && !S.project.analysis?.loudness) $("#btn-auto").disabled = true;
}
async function onJobDone(j) {
  if (j.kind === "analyze") {
    toast("Analyse terminée. Vous pouvez lancer le montage automatique.");
    await refreshAnalysis();
  } else if (j.kind === "auto") {
    const names = j.result.montages;
    toast(names.length > 1 ? `${names.length} montages créés.` : "Montage créé. Vérifiez les extraits puis exportez.");
    await refreshMontages(names[0]);
  } else if (j.kind === "render") {
    showResult(j.result.file);
    toast("Vidéo exportée.");
  }
}

// ---------- montage : réglages ----------
function fillSettings() {
  const m = S.montage;
  $("#m-title").value = m.title || "";
  $("#m-subtitle").value = m.subtitle || "";
  $("#m-outro").value = m.outro || "";
  $("#m-outro-sub").value = m.outro_sub || "";
  $("#m-format").value = m.format || "16:9";
  $("#m-res").value = String(m.resolution >= 1080 ? 1080 : 720);
  $("#m-captions").checked = !!m.captions;
  const mus = m.music || {};
  $("#m-music-name").textContent = mus.file ? mus.file.split(/[\\/]/).pop() : "Aucune";
  $("#m-music-clear").hidden = !mus.file;
  $("#m-music-vol").value = Math.round((mus.volume ?? 0.25) * 100);
}
function bindSetting(sel, key, conv = v => v) {
  $(sel).addEventListener("input", () => {
    if (!S.montage) return;
    S.montage[key] = conv($(sel).type === "checkbox" ? $(sel).checked : $(sel).value);
    changed(false);
  });
}
bindSetting("#m-title", "title");
bindSetting("#m-subtitle", "subtitle");
bindSetting("#m-outro", "outro");
bindSetting("#m-outro-sub", "outro_sub");
bindSetting("#m-format", "format");
bindSetting("#m-res", "resolution", Number);
bindSetting("#m-captions", "captions");
$("#m-music-vol").addEventListener("input", () => {
  if (!S.montage) return;
  S.montage.music = { ...(S.montage.music || {}), volume: $("#m-music-vol").value / 100 };
  changed(false);
});
$("#m-music-file").addEventListener("change", e => {
  const f = e.target.files[0];
  if (!f || !S.montage) return;
  const xhr = new XMLHttpRequest();
  xhr.open("POST", `/api/projects/${S.slug}/upload?kind=music&filename=${encodeURIComponent(f.name)}`);
  xhr.onload = () => {
    if (xhr.status >= 300) return toast(JSON.parse(xhr.responseText).error, true);
    const r = JSON.parse(xhr.responseText);
    S.montage.music = { ...(S.montage.music || {}), file: r.path, duck: true };
    fillSettings();
    changed(false);
  };
  xhr.send(f);
});
$("#m-music-clear").addEventListener("click", () => {
  S.montage.music = { ...(S.montage.music || {}), file: null };
  fillSettings();
  changed(false);
});

// ---------- montage : extraits ----------
function montageDuration(m) {
  if (!m) return 0;
  let t = m.title ? 2.5 : 0;
  m.clips.forEach((c, i) => {
    const d = (c.out - c.in) / (c.speed || 1);
    let tr = 0;
    if (i === 0 && m.title) tr = 0.5;
    else if (i > 0 && c.transition) tr = Math.min(c.transition.startsWith("fade") && c.transition !== "fade" ? 0.6 : 0.4, d / 3);
    t += d - tr;
  });
  return t;
}
function saidBetween(a, b) {
  return S.segments.filter(s => s.end > a && s.start < b).map(s => s.text).join(" ");
}
function renderClips() {
  const ol = $("#clips");
  ol.innerHTML = "";
  const m = S.montage;
  $("#clips-empty").hidden = !!(m && m.clips.length);
  $("#btn-del-montage").disabled = !m;
  if (!m) { updateStats(); drawAll(); return; }
  const tpl = $("#tpl-clip");
  m.clips.forEach((c, i) => {
    const li = tpl.content.firstElementChild.cloneNode(true);
    li.dataset.i = i;
    $(".num", li).textContent = i + 1;
    $(".thumb", li).src = `/api/projects/${S.slug}/thumb?t=${(c.in + Math.min(1.5, (c.out - c.in) / 2)).toFixed(1)}`;
    $(".t-in", li).textContent = tc(c.in);
    $(".t-out", li).textContent = tc(c.out);
    $(".dur", li).textContent = "  " + dur((c.out - c.in) / (c.speed || 1));
    $(".said", li).textContent = saidBetween(c.in, c.out);
    $(".f-zoom", li).checked = !!c.zoom;
    $(".f-trans", li).value = c.transition || "";
    $(".f-speed", li).value = String(c.speed || 1);
    $(".f-text", li).value = c.text || "";
    $(".f-chapter", li).value = c.chapter || "";
    if (i === 0) $(".f-trans", li).disabled = true;
    ol.appendChild(li);
  });
  updateStats();
  drawAll();
}
function updateStats() {
  const m = S.montage;
  const n = m ? m.clips.length : 0;
  $("#m-count").textContent = `${n} extrait${n > 1 ? "s" : ""}`;
  $("#m-dur").textContent = dur(montageDuration(m));
}
function changed(rerender = true) {
  if (rerender) renderClips(); else updateStats();
  $("#m-saved").textContent = "Modifications non enregistrées";
  clearTimeout(S.saveTimer);
  S.saveTimer = setTimeout(saveMontage, 700);
}
async function saveMontage() {
  if (!S.montage || !S.montageName) return;
  clearTimeout(S.saveTimer);
  try {
    await api(`/api/projects/${S.slug}/montages/${S.montageName}`, { method: "PUT", json: S.montage });
    $("#m-saved").textContent = "Enregistré";
  } catch (e) { toast(e.message, true); }
}
$("#clips").addEventListener("click", e => {
  const li = e.target.closest(".clip");
  if (!li) return;
  const i = +li.dataset.i, c = S.montage.clips[i], v = $("#video");
  const b = e.target.closest("button");
  if (!b) return;
  if (b.classList.contains("t-in")) seek(c.in);
  else if (b.classList.contains("t-out")) seek(Math.max(0, c.out - 2));
  else if (b.classList.contains("a-play")) playSequence([c], i);
  else if (b.classList.contains("a-setin")) {
    if (v.currentTime >= c.out - 0.2) return toast("L'entrée doit être avant la sortie.", true);
    c.in = +v.currentTime.toFixed(2); changed();
  } else if (b.classList.contains("a-setout")) {
    if (v.currentTime <= c.in + 0.2) return toast("La sortie doit être après l'entrée.", true);
    c.out = +v.currentTime.toFixed(2); changed();
  } else if (b.classList.contains("a-up") && i > 0) {
    [S.montage.clips[i - 1], S.montage.clips[i]] = [c, S.montage.clips[i - 1]]; changed();
  } else if (b.classList.contains("a-down") && i < S.montage.clips.length - 1) {
    [S.montage.clips[i + 1], S.montage.clips[i]] = [c, S.montage.clips[i + 1]]; changed();
  } else if (b.classList.contains("a-del")) {
    S.montage.clips.splice(i, 1); changed();
  }
});
$("#clips").addEventListener("input", e => {
  const li = e.target.closest(".clip");
  if (!li) return;
  const c = S.montage.clips[+li.dataset.i];
  const t = e.target;
  if (t.classList.contains("f-zoom")) c.zoom = t.checked;
  else if (t.classList.contains("f-trans")) c.transition = t.value || null;
  else if (t.classList.contains("f-speed")) { c.speed = +t.value; changed(); return; }
  else if (t.classList.contains("f-text")) c.text = t.value;
  else if (t.classList.contains("f-chapter")) c.chapter = t.value;
  changed(false);
});

$("#montage-select").addEventListener("change", async e => {
  await saveMontage();
  if (e.target.value) openMontage(e.target.value);
});
$("#btn-new-montage").addEventListener("click", async () => {
  await saveMontage();
  const base = "montage-perso";
  let name = base, k = 2;
  while ((S.project.montages || []).some(m => m.name === name)) name = `${base}-${k++}`;
  S.montage = { kind: "manuel", source: S.project.source, format: "16:9",
    resolution: Math.min(1080, S.project.info?.height || 1080), fps: S.project.info?.fps || 30,
    title: "", subtitle: "", outro: "", outro_sub: "", captions: false, clips: [], music: {} };
  S.montageName = name;
  await saveMontage();
  await refreshMontages(name);
  toast("Montage vide créé. Marquez une entrée et une sortie, puis « Ajouter l'extrait ».");
});
$("#btn-del-montage").addEventListener("click", async () => {
  if (!S.montageName || !confirm(`Supprimer le montage « ${S.montageName} » ?`)) return;
  await api(`/api/projects/${S.slug}/montages/${S.montageName}`, { method: "DELETE" });
  S.montageName = null;
  await refreshMontages();
});

// ---------- lecteur ----------
const video = $("#video");
function seek(t) { video.currentTime = Math.max(0, t); }
function togglePlay() { video.paused ? video.play() : video.pause(); }
video.addEventListener("play", () => ($("#btn-play").textContent = "Pause"));
video.addEventListener("pause", () => ($("#btn-play").textContent = "Lire"));
video.addEventListener("timeupdate", onTime);
video.addEventListener("seeked", onTime);
function onTime() {
  const t = video.currentTime;
  $("#tc-cur").textContent = tc(t);
  const seg = S.segments.find(s => t >= s.start && t < s.end + 0.3);
  $("#caption-line").textContent = seg ? seg.text : "";
  if (S.seq) stepSequence();
  drawAll();
}
$(".transport").addEventListener("click", e => {
  const a = e.target.closest("button")?.dataset.act;
  if (!a) return;
  if (a === "play") { S.seq = null; togglePlay(); }
  if (a === "back5") seek(video.currentTime - 5);
  if (a === "fwd5") seek(video.currentTime + 5);
  if (a === "in") setMark("in");
  if (a === "out") setMark("out");
  if (a === "add") addClipFromMarks();
});
function setMark(which) {
  const t = +video.currentTime.toFixed(2);
  if (which === "in") S.markIn = t; else S.markOut = t;
  renderMarks();
}
function renderMarks() {
  const a = S.markIn, b = S.markOut;
  $("#marks").innerHTML = (a == null && b == null)
    ? "Placez une entrée et une sortie pour créer un extrait."
    : `Entrée <span class="v">${a == null ? "–" : tc(a, true)}</span>&emsp;Sortie <span class="v">${b == null ? "–" : tc(b, true)}</span>`
      + (a != null && b != null && b > a ? `&emsp;durée ${dur(b - a)}` : "");
  drawAll();
}
async function addClipFromMarks() {
  if (S.markIn == null || S.markOut == null || S.markOut <= S.markIn + 0.2)
    return toast("Placez une entrée (I) puis une sortie (O) après l'entrée.", true);
  if (!S.montage) { $("#btn-new-montage").click(); await new Promise(r => setTimeout(r, 400)); }
  const c = { in: S.markIn, out: S.markOut, zoom: false, transition: null, text: "", chapter: "", speed: 1 };
  // insère au bon endroit chronologique si le montage est trié
  const clips = S.montage.clips;
  let idx = clips.findIndex(x => x.in > c.in);
  if (idx < 0) idx = clips.length;
  clips.splice(idx, 0, c);
  S.markIn = S.markOut = null;
  renderMarks();
  changed();
  toast(`Extrait ajouté en position ${idx + 1}.`);
}

// Lecture du montage sans rendu : enchaîne les extraits dans le lecteur.
function playSequence(clips, startIndex = 0) {
  if (!clips.length) return;
  S.seq = { clips, i: 0, base: startIndex };
  seek(clips[0].in);
  video.playbackRate = clips[0].speed || 1;
  video.play();
  highlightPlaying();
}
function stepSequence() {
  const q = S.seq;
  const c = q.clips[q.i];
  if (video.currentTime >= c.out - 0.05) {
    q.i++;
    if (q.i >= q.clips.length) {
      video.pause(); video.playbackRate = 1; S.seq = null; highlightPlaying(); return;
    }
    const n = q.clips[q.i];
    video.playbackRate = n.speed || 1;
    seek(n.in);
    highlightPlaying();
  }
}
function highlightPlaying() {
  $$(".clip").forEach(li => li.classList.remove("playing"));
  if (!S.seq) return;
  const li = $(`.clip[data-i="${S.seq.base + S.seq.i}"]`);
  if (li) { li.classList.add("playing"); li.scrollIntoView({ block: "nearest" }); }
}
$("#btn-play-montage").addEventListener("click", () => {
  if (!S.montage?.clips.length) return toast("Le montage est vide.", true);
  playSequence(S.montage.clips, 0);
});

// ---------- sismographe ----------
function prepCanvas(cv) {
  const r = cv.getBoundingClientRect(), dpr = window.devicePixelRatio || 1;
  if (cv.width !== Math.round(r.width * dpr)) { cv.width = Math.round(r.width * dpr); cv.height = Math.round(cv.clientHeight * dpr); }
  const ctx = cv.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  return [ctx, r.width, cv.clientHeight];
}
const css = n => getComputedStyle(document.documentElement).getPropertyValue(n).trim();
function drawRange(cv, t0, t1) {
  const [ctx, w, h] = prepCanvas(cv);
  ctx.clearRect(0, 0, w, h);
  const span = t1 - t0;
  if (span <= 0) return;
  const x = t => (t - t0) / span * w;
  // extraits retenus (jaune)
  if (S.montage) {
    ctx.fillStyle = "rgba(242,179,61,.22)";
    S.montage.clips.forEach(c => { if (c.out > t0 && c.in < t1) ctx.fillRect(x(c.in), 0, Math.max(1.5, x(c.out) - x(c.in)), h); });
  }
  // volume
  const rms = S.rms;
  if (rms.length) {
    const vals = rms.filter(v => v > -80).sort((a, b) => a - b);
    const lo = vals.length ? vals[Math.floor(vals.length * 0.05)] : -60;
    const hi = vals.length ? vals[vals.length - 1] : -10;
    const cols = Math.floor(w);
    ctx.fillStyle = css("--muted");
    for (let px = 0; px < cols; px++) {
      const a = Math.floor(t0 + px / w * span), b = Math.max(a + 1, Math.floor(t0 + (px + 1) / w * span));
      let mx = -90;
      for (let k = a; k < b && k < rms.length; k++) if (rms[k] > mx) mx = rms[k];
      const f = Math.max(0, Math.min(1, (mx - lo) / Math.max(1, hi - lo)));
      const bh = Math.max(1, f * (h - 6));
      ctx.fillRect(px, h - bh - 1, 1, bh);
    }
    if (S.montage) { // surligne le volume des passages retenus
      ctx.fillStyle = css("--amber");
      S.montage.clips.forEach(c => {
        for (let px = Math.max(0, Math.floor(x(c.in))); px < Math.min(cols, Math.ceil(x(c.out))); px++) {
          const a = Math.floor(t0 + px / w * span), b = Math.max(a + 1, Math.floor(t0 + (px + 1) / w * span));
          let mx = -90;
          for (let k = a; k < b && k < rms.length; k++) if (rms[k] > mx) mx = rms[k];
          const f = Math.max(0, Math.min(1, (mx - lo) / Math.max(1, hi - lo)));
          const bh = Math.max(1, f * (h - 6));
          ctx.fillRect(px, h - bh - 1, 1, bh);
        }
      });
    }
  } else {
    ctx.fillStyle = css("--muted");
    ctx.font = "12px system-ui";
    ctx.fillText("Lancez l'analyse pour voir le volume du live.", 10, h / 2 + 4);
  }
  // marques entrée / sortie
  ctx.fillStyle = css("--cyan");
  [S.markIn, S.markOut].forEach(t => { if (t != null && t >= t0 && t <= t1) ctx.fillRect(x(t) - 1, 0, 2, h); });
  if (S.markIn != null && S.markOut != null && S.markOut > S.markIn) {
    ctx.fillStyle = "rgba(92,200,224,.16)";
    ctx.fillRect(x(S.markIn), 0, x(S.markOut) - x(S.markIn), h);
  }
  // tête de lecture
  const t = video.currentTime || 0;
  if (t >= t0 && t <= t1) { ctx.fillStyle = css("--red"); ctx.fillRect(x(t) - 1, 0, 2, h); }
}
let drawPending = false;
function drawAll() {
  if (drawPending) return;
  drawPending = true;
  requestAnimationFrame(() => {
    drawPending = false;
    const D = S.project?.info?.duration || video.duration || 0;
    if (!D || $("#view-editor").hidden) return;
    drawRange($("#overview"), 0, D);
    const t = video.currentTime || 0;
    drawRange($("#detail"), Math.max(0, t - 45), Math.max(90, t + 45));
  });
}
function canvasSeek(cv, t0, t1) {
  cv.addEventListener("click", e => {
    const r = cv.getBoundingClientRect();
    const [a, b] = t0(), tt = a + (e.clientX - r.left) / r.width * (b - a);
    S.seq = null;
    seek(tt);
  });
}
canvasSeek($("#overview"), () => [0, S.project?.info?.duration || video.duration || 1]);
canvasSeek($("#detail"), () => { const t = video.currentTime || 0; return [Math.max(0, t - 45), Math.max(90, t + 45)]; });
window.addEventListener("resize", drawAll);

// ---------- recherche ----------
$("#search").addEventListener("input", e => {
  const q = e.target.value.trim().toLowerCase();
  const ol = $("#search-results");
  if (q.length < 2) { ol.innerHTML = ""; return; }
  if (!S.segments.length) { ol.innerHTML = `<li class="muted">Transcrivez d'abord la parole (étape 1).</li>`; return; }
  const hits = S.segments.filter(s => s.text.toLowerCase().includes(q)).slice(0, 200);
  ol.innerHTML = hits.map(s => {
    const txt = escapeHtml(s.text);
    const re = new RegExp(q.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"), "ig");
    return `<li data-t="${s.start}"><span class="tc">${tc(s.start)}</span>${txt.replace(re, m => `<mark>${m}</mark>`)}</li>`;
  }).join("") || `<li class="muted">Aucun résultat.</li>`;
});
$("#search-results").addEventListener("click", e => {
  const li = e.target.closest("li[data-t]");
  if (li) { S.seq = null; seek(+li.dataset.t - 2); video.play(); }
});

// ---------- actions IA / export ----------
const MODE_HELP = {
  bestof: "Garde les moments les plus forts (réactions, cris, rires) jusqu'à la durée visée.",
  derush: "Garde toute la vidéo mais retire les blancs, quand personne ne parle.",
  shorts: "Crée 3 extraits verticaux de 20 à 50 s avec gros sous-titres.",
};
function syncMode() {
  const m = getMode();
  $("#mode-help").textContent = MODE_HELP[m];
  $("#field-target").hidden = m !== "bestof";
  $("#field-format").hidden = m === "shorts";
  $("#opt-style").hidden = m === "shorts";
}
$("#opt-mode").addEventListener("change", syncMode);
$("#opt-target").addEventListener("input", e => ($("#target-out").textContent = `${e.target.value} min`));

$("#btn-analyze").addEventListener("click", async () => {
  try {
    const j = await api(`/api/projects/${S.slug}/analyze`, { method: "POST", json: {
      transcribe: $("#opt-transcribe").checked, model: $("#opt-model").value, language: "fr" } });
    followJob(j);
  } catch (e) { toast(e.message, true); }
});
$("#btn-auto").addEventListener("click", async () => {
  await saveMontage();
  try {
    const j = await api(`/api/projects/${S.slug}/auto`, { method: "POST", json: {
      mode: getMode(), target: $("#opt-target").value * 60, style: getStyle(),
      captions: $("#opt-captions").checked, format: $("#opt-format").value } });
    followJob(j);
  } catch (e) { toast(e.message, true); }
});
async function startRender(preview) {
  if (!S.montage?.clips.length) return toast("Le montage est vide.", true);
  await saveMontage();
  try {
    const j = await api(`/api/projects/${S.slug}/montages/${S.montageName}/render`, { method: "POST", json: { preview } });
    followJob(j);
  } catch (e) { toast(e.message, true); }
}
$("#btn-preview").addEventListener("click", () => startRender(true));
$("#btn-render").addEventListener("click", () => startRender(false));
$("#job-cancel").addEventListener("click", () => S.job && api(`/api/jobs/${S.job.id}/cancel`, { method: "POST" }));

function showResult(file) {
  const box = $("#result");
  const m = (S.project.montages || []).find(x => x.name === S.montageName);
  file = file || (m && (m.exports.find(e => !e.includes("_apercu")) || m.exports[0]));
  if (!file) { box.hidden = true; return; }
  const url = `/api/projects/${S.slug}/export/${file}`;
  box.hidden = false;
  box.innerHTML = `<video controls preload="metadata" src="${url}?v=${Date.now()}"></video>
    <div class="row"><span class="muted small">${escapeHtml(file)}</span><span class="spacer"></span>
    <a href="${url}?download=1">Télécharger</a><button class="ghost small" id="btn-open-folder">Ouvrir le dossier</button></div>`;
  $("#btn-open-folder").onclick = () => api(`/api/projects/${S.slug}/open`, { method: "POST" }).catch(e => toast(e.message, true));
}

// ---------- clavier ----------
document.addEventListener("keydown", e => {
  if (e.target.matches("input, select, textarea") || e.ctrlKey || e.metaKey || e.altKey) return;
  if ($("#view-editor").hidden) return;
  const k = e.key.toLowerCase();
  if (k === " ") { e.preventDefault(); S.seq = null; togglePlay(); }
  else if (k === "i") setMark("in");
  else if (k === "o") setMark("out");
  else if (k === "a") addClipFromMarks();
  else if (k === "j") seek(video.currentTime - 5);
  else if (k === "l") seek(video.currentTime + 5);
  else if (k === "arrowleft") seek(video.currentTime - (e.shiftKey ? 0.1 : 1));
  else if (k === "arrowright") seek(video.currentTime + (e.shiftKey ? 0.1 : 1));
  else return;
});

// ---------- démarrage ----------
$("#project-select").addEventListener("change", async e => { await saveMontage(); openProject(e.target.value); });
$("#btn-new-project").addEventListener("click", async () => {
  const name = prompt("Nom du nouveau projet :", "");
  if (name && name.trim()) createProject(name.trim()).catch(err => toast(err.message, true));
});
$("#form-first-project").addEventListener("submit", e => {
  e.preventDefault();
  createProject($("#first-project-name").value.trim()).catch(err => toast(err.message, true));
});
const dz = $("#dropzone");
dz.addEventListener("click", () => $("#file-input").click());
dz.addEventListener("keydown", e => { if (e.key === "Enter" || e.key === " ") $("#file-input").click(); });
dz.addEventListener("dragover", e => { e.preventDefault(); dz.classList.add("over"); });
dz.addEventListener("dragleave", () => dz.classList.remove("over"));
dz.addEventListener("drop", e => { e.preventDefault(); dz.classList.remove("over"); if (e.dataTransfer.files[0]) uploadFile(e.dataTransfer.files[0]); });
$("#file-input").addEventListener("change", e => e.target.files[0] && uploadFile(e.target.files[0]));
$("#form-path").addEventListener("submit", async e => {
  e.preventDefault();
  try {
    await api(`/api/projects/${S.slug}/import`, { method: "POST", json: { path: $("#path-input").value } });
    toast("Vidéo ajoutée. Lancez l'analyse pour commencer.");
    await openProject(S.slug);
  } catch (err) { toast(err.message, true); }
});
window.addEventListener("beforeunload", () => { if (S.saveTimer) saveMontage(); });

(async function init() {
  syncMode();
  try {
    S.info = await api("/api/info");
    await loadProjects();
  } catch (e) { toast("Le serveur ne répond pas. La fenêtre du monteur est-elle ouverte ?", true); }
})();
