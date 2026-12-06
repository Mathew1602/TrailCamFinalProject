/* Trail Camera PWA: Live / Detections / Settings, SSE alerts with siren + flash, Web Push. */
"use strict";

const $ = (sel) => document.querySelector(sel);
const PAGE = 24;
const state = { offset: 0, total: 0, filter: "", galleryLoaded: false, settings: null, species: [],
  defaults: null, viewing: null, alertTimer: null };

// ---------- helpers ----------
async function api(path, opts = {}) {
  const res = await fetch(path, {
    headers: opts.body ? { "Content-Type": "application/json" } : {},
    ...opts,
    body: opts.body ? JSON.stringify(opts.body) : undefined,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail || `${res.status} ${res.statusText}`);
  return data;
}

function toast(msg, ms = 2500) {
  const t = $("#toast");
  t.textContent = msg;
  t.classList.remove("hidden");
  clearTimeout(t._timer);
  t._timer = setTimeout(() => t.classList.add("hidden"), ms);
}

const fmtTime = (ts) => new Date(ts * 1000).toLocaleString([], { month: "short", day: "numeric",
  hour: "2-digit", minute: "2-digit", second: "2-digit" });
const pct = (c) => (c == null ? "" : `${Math.round(c * 100)}%`);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;",
  '"': "&quot;", "'": "&#39;" }[c]));

function describe(ev) {
  const parts = [fmtTime(ev.ts)];
  if (ev.conf != null) parts.push(pct(ev.conf));
  if (ev.zone) parts.push(`zone ${ev.zone}`);
  if (ev.direction) parts.push(ev.direction);
  if (ev.refined_label && ev.refined_label !== ev.label) parts.push(`YOLO: ${ev.label}`);
  if (ev.species_status === "pending") parts.push("SpeciesNet waiting (stop tracking to run it)");
  if (ev.species_status === "running") parts.push("SpeciesNet checking…");
  return parts.join(" · ");
}

const SN_TAGS = { pending: '<span class="tag sn">SpeciesNet waiting</span>',
  running: '<span class="tag sn run">SpeciesNet checking…</span>' };

// ---------- routing ----------
function currentTab() {
  const hash = location.hash || "#/live";
  if (/^#\/event\//.test(hash)) return "detections";
  const tab = hash.replace("#/", "");
  return ["live", "detections", "settings"].includes(tab) ? tab : "live";
}

function route() {
  const m = (location.hash || "").match(/^#\/event\/(\d+)/);
  const tab = currentTab();
  for (const v of ["live", "detections", "settings"]) {
    $(`#view-${v}`).classList.toggle("hidden", v !== tab);
    document.querySelector(`.tabs a[data-tab=${v}]`).classList.toggle("active", v === tab);
  }
  setStream(tab === "live");
  if (tab === "detections" && !state.galleryLoaded) loadGallery(true);
  if (tab === "settings") loadSettings();
  if (m) openEvent(Number(m[1]));
}

// ---------- live: AI-running badge + PIR lights ----------
const ml = { active: false, since: 0, reason: null, mode: null, night: false, frames: null, tracking: true };

function setMl(s) {
  const wasActive = ml.active;
  ml.active = !!s.ml_active; ml.reason = s.armed_reason; ml.mode = s.ml_mode; ml.night = !!s.night;
  ml.frames = s.ml_frames;
  if (s.tracking !== undefined) ml.tracking = !!s.tracking;
  $("#btn-tracking-stop").classList.toggle("hidden", !ml.tracking);
  $("#btn-tracking-start").classList.toggle("hidden", ml.tracking);
  if (ml.active && (!wasActive || s.ml_since != null)) ml.since = Date.now() - (s.ml_since || 0) * 1000;
  renderMl();
}

function renderMl() {
  const b = $("#ml-badge");
  b.classList.toggle("on", ml.active);
  b.classList.toggle("night", ml.night && ml.tracking);
  b.classList.toggle("paused", !ml.tracking);
  if (!ml.tracking) b.textContent = "⏸ Tracking stopped";
  else if (ml.night) b.textContent = "🌙 Night: AI off, PIR alerts only";
  else if (ml.active && ml.mode === "always") b.textContent = "🧠 AI detecting (always on)";
  else if (ml.active) {
    const secs = Math.max(0, Math.round((Date.now() - ml.since) / 1000));
    const why = (ml.reason || "motion").replace("->", "→");
    b.textContent = `🧠 AI detecting · ${why} · ${secs}s`;
  } else b.textContent = ml.mode === "any" ? "AI idle · waiting for motion" : "AI idle · waiting for FAR → NEAR";
}
setInterval(() => { if (ml.active) renderMl(); }, 1000);

function setPir(p) {
  for (const n of ["FAR", "NEAR"]) $(`#pir-${n}`).classList.toggle("on", !!p[n]);
}

// ---------- live ----------
function setStream(on) {
  const img = $("#stream");
  if (on && !img.src.includes("stream.mjpg")) img.src = `/api/stream.mjpg?t=${Date.now()}`;
  if (!on && img.src) img.removeAttribute("src");    // stop the stream when the tab is hidden
}

$("#stream").addEventListener("error", () => {
  setTimeout(() => { if (!$("#view-live").classList.contains("hidden")) { $("#stream").removeAttribute("src"); setStream(true); } }, 2000);
});

// The Pi got a new version of the website: reload so the page isn't running old code.
// Waits while the Settings tab is open, so unsaved changes aren't lost.
let appVersion = null;
function checkAppVersion(v) {
  if (!v) return;
  if (appVersion === null) appVersion = v;
  else if (v !== appVersion && currentTab() !== settings) location.reload();
}

async function refreshStatus() {
  try {
    const s = await api("/api/status");
    const items = [
      ["Light", s.lux == null ? "?" : `${s.lux} lux`],
      ["Mode", s.night ? "Night" : "Day"],
      ["AI frames", s.ml_frames == null ? "-" : s.ml_frames],
      ["FPS", s.ml_active ? s.fps : 0],
      ["CPU", s.cpu_temp == null ? "?" : `${s.cpu_temp}°C`],
      ["Disk", `${s.disk_percent}%`],
      ["PIR", s.pir ? `${s.pir.FAR ? "FAR●" : "FAR○"} ${s.pir.NEAR ? "NEAR●" : "NEAR○"}` : "n/a"],
      ["Events", s.events_total],
    ];
    if (s.mock) items.unshift(["", "MOCK"]);
    $("#statusbar").innerHTML = items.map(([k, v]) => `<span><b>${k}</b>${esc(v)}</span>`).join("");
    setMl(s);
    renderSn(s.speciesnet);
    checkAppVersion(s.app_version);
    const lim = state.settings && state.settings.clips_max_mb;
    $("#clips-usage").textContent = `Video clips: ${s.clips_mb} MB${lim ? ` of ${lim} MB` : ""} (${s.clips_count} clips)`;
    if (s.pir) setPir(s.pir);
    $("#rec-badge").classList.toggle("hidden", !s.recording);
    $("#dets").textContent = s.detections.length
      ? "Seeing: " + s.detections.map((d) => `${d.label} ${pct(d.conf)}`).join(", ") : "";
    $("#night-mode").value = s.night_override == null ? "auto" : (s.night_override ? "night" : "day");
  } catch { /* offline */ }
}

// ---------- SpeciesNet panel: runs only while tracking is stopped ----------
const sn = { s: null, at: 0 };

function renderSn(s) {
  if (!s) return;
  sn.s = s; sn.at = Date.now();
  const panel = $("#sn-panel");
  const show = s.available && s.enabled;
  panel.classList.toggle("hidden", !show);
  if (!show) return;
  const n = s.pending || 0;
  const photos = (k) => `${k} photo${k === 1 ? "" : "s"}`;
  let text, cls = "";
  if (s.processing && s.current) {
    const secs = s.current.secs + Math.round((Date.now() - sn.at) / 1000);
    const more = Math.max(0, n - 1);
    text = `🔬 SpeciesNet processing: ${esc(s.current.label)} (#${s.current.id}) · ${secs}s` +
      (more ? ` · ${photos(more)} more waiting` : "") +
      (s.tracking ? " · pausing after this photo" : "");
    cls = "run";
  } else if (n && s.tracking) {
    text = `🦊 SpeciesNet: ${photos(n)} waiting. Stop tracking to identify the species (about 30 s each).`;
    cls = "wait";
  } else if (n) {
    text = `🔬 SpeciesNet starting: ${photos(n)} to check…`;
    cls = "run";
  } else {
    text = "✓ SpeciesNet: all photos checked";
  }
  $("#sn-text").innerHTML = text;
  panel.className = `sn-panel ${cls}`;
  $("#sn-bar").classList.toggle("hidden", cls !== "run");
  $("#btn-sn-run").classList.toggle("hidden", !(n && s.tracking && !s.processing));
}
setInterval(() => { if (sn.s && sn.s.processing) renderSn(sn.s); }, 1000);
$("#btn-sn-run").onclick = () => setTracking(false);

async function setTracking(enabled) {
  const waiting = (sn.s && sn.s.enabled && sn.s.pending) || 0;
  const stopMsg = "Stop tracking? No detection, motion alerts or buzzer until you enable it again." +
    (waiting ? `

SpeciesNet will identify ${waiting} waiting photo${waiting === 1 ? "" : "s"} (about 30 s each).` : "");
  if (!enabled && !confirm(stopMsg)) return;
  if (enabled && sn.s && sn.s.processing &&
      !confirm("SpeciesNet is still checking photos. Enable tracking? SpeciesNet pauses; the current photo finishes first.")) return;
  try {
    const r = await api("/api/tracking", { method: "POST", body: { enabled } });
    toast(r.enabled ? "Tracking enabled" : "Tracking stopped");
    refreshStatus();
  } catch (e) { toast(e.message); }
}
$("#btn-tracking-stop").onclick = () => setTracking(false);
$("#btn-tracking-start").onclick = () => setTracking(true);

$("#btn-test-alert").onclick = async () => {
  try { await api("/api/events/test", { method: "POST", body: { label: "Bear" } }); }
  catch (e) { toast(e.message); }
};
$("#btn-test-deterrent").onclick = async () => {
  try {
    const r = await api("/api/deterrent/test", { method: "POST", body: { seconds: 3 } });
    toast(r.fired ? "Buzzer and light on for 3 s" : "Deterrent already running");
  } catch (e) { toast(e.message); }
};
$("#night-mode").onchange = async (e) => {
  try { await api("/api/night", { method: "POST", body: { mode: e.target.value } }); refreshStatus(); }
  catch (err) { toast(err.message); }
};

// ---------- gallery ----------
function card(ev, isNew = false) {
  const el = document.createElement("div");
  el.className = "card" + (isNew ? " new" : "");
  el.dataset.id = ev.id;
  el.innerHTML = `
    <div class="thumb">${ev.snapshot_url ? `<img loading="lazy" src="${esc(ev.snapshot_url)}" alt="">` : ""}
      ${ev.clip_url ? '<span class="play">▶ clip</span>' : ""}</div>
    <div class="info">
      <div class="label"><span>${esc(ev.display_label)}</span>
        <span class="tags">${SN_TAGS[ev.species_status] || ""}${ev.zone ? `<span class="tag">${esc(ev.zone)}</span>` : ""}${ev.alerted ? '<span class="tag hot">alert</span>' : `<span class="tag">${esc(ev.source)}</span>`}</span></div>
      <div class="meta">${esc(describe(ev))}</div>
    </div>`;
  el.onclick = () => { location.hash = `#/event/${ev.id}`; };
  return el;
}

async function loadGallery(reset) {
  if (reset) { state.offset = 0; $("#gallery").innerHTML = ""; }
  try {
    const q = new URLSearchParams({ limit: PAGE, offset: state.offset });
    if (state.filter) q.set("label", state.filter);
    const data = await api(`/api/events?${q}`);
    state.total = data.total;
    state.offset += data.items.length;
    state.galleryLoaded = true;
    data.items.forEach((ev) => $("#gallery").appendChild(card(ev)));
    const sel = $("#filter");
    const current = sel.value;
    sel.innerHTML = '<option value="">All detections</option>' +
      data.labels.map((l) => `<option${l === current ? " selected" : ""}>${esc(l)}</option>`).join("");
    updateGalleryFooter();
  } catch (e) { toast(e.message); }
}

function updateGalleryFooter() {
  const shown = $("#gallery").children.length;
  $("#count").textContent = `${shown} of ${state.total}`;
  $("#empty").classList.toggle("hidden", shown > 0);
  $("#btn-more").classList.toggle("hidden", state.offset >= state.total);
}

$("#btn-more").onclick = () => loadGallery(false);
$("#filter").onchange = (e) => { state.filter = e.target.value; loadGallery(true); };

document.querySelectorAll(".btn-delete-clips").forEach((btn) => {
  btn.onclick = async () => {
    if (!confirm("Delete ALL video clips? The detections and their photos stay in the gallery.")) return;
    try {
      const r = await api("/api/clips", { method: "DELETE" });
      if ($("#viewer").open) closeViewer();
      toast(`Deleted ${r.deleted} clips (${r.freed_mb} MB)` + (r.skipped ? `, ${r.skipped} still recording` : ""), 4000);
      refreshStatus();
    } catch (e) { toast(e.message); }
  };
});

document.querySelectorAll(".btn-delete-all").forEach((btn) => {
  btn.onclick = async () => {
    if (!confirm("Delete ALL detections, photos and clips? This can't be undone.")) return;
    try {
      const r = await api("/api/events", { method: "DELETE" });
      toast(`Deleted ${r.deleted} detections`, 4000);
      loadGallery(true);
      refreshStatus();
    } catch (e) { toast(e.message); }
  };
});

// ---------- event viewer ----------
async function openEvent(id) {
  let ev;
  try { ev = await api(`/api/events/${id}`); } catch (e) { toast(e.message); location.hash = "#/detections"; return; }
  state.viewing = ev;
  $("#viewer-title").textContent = ev.display_label;
  $("#viewer-meta").textContent = describe(ev);
  const video = $("#viewer-video"), img = $("#viewer-img");
  video.classList.toggle("hidden", !ev.clip_url);
  img.classList.toggle("hidden", !!ev.clip_url || !ev.snapshot_url);
  if (ev.clip_url) { video.poster = ev.snapshot_url || ""; video.src = ev.clip_url; }
  else video.removeAttribute("src");
  if (ev.snapshot_url) img.src = ev.snapshot_url;
  $("#viewer-download").classList.toggle("hidden", !ev.clip_url);
  $("#viewer-download").href = ev.clip_url || "#";
  if (!$("#viewer").open) $("#viewer").showModal();
}

function closeViewer() {
  const v = $("#viewer-video");
  v.pause(); v.removeAttribute("src"); v.load();
  if ($("#viewer").open) $("#viewer").close();
  if (location.hash.startsWith("#/event/")) history.replaceState(null, "", "#/detections");
}
$("#viewer-close").onclick = closeViewer;
$("#viewer").addEventListener("close", closeViewer);
$("#viewer-delete").onclick = async () => {
  if (!state.viewing || !confirm("Delete this detection and its files?")) return;
  try {
    await api(`/api/events/${state.viewing.id}`, { method: "DELETE" });
    closeViewer();
    toast("Deleted");
  } catch (e) { toast(e.message); }
};

// ---------- settings ----------
const form = $("#settings-form");

function renderSpecies(selected) {
  const term = $("#species-search").value.trim().toLowerCase();
  const all = [...new Set([...state.species, ...selected])].sort();
  $("#species").innerHTML = all
    .filter((s) => !term || s.toLowerCase().includes(term))
    .map((s) => `<label class="check"><input type="checkbox" value="${esc(s)}"${selected.includes(s) ? " checked" : ""}> ${esc(s)}</label>`)
    .join("");
}

function selectedSpecies() {
  const shown = [...$("#species").querySelectorAll("input")];
  const keep = state.settings.alert_species.filter((s) => !shown.some((i) => i.value === s));
  return [...keep, ...shown.filter((i) => i.checked).map((i) => i.value)];
}

async function loadSettings() {
  try {
    const data = await api("/api/settings");
    state.settings = data.settings; state.species = data.species; state.defaults = data.defaults;
    for (const [k, v] of Object.entries(data.settings)) {
      const input = form.elements[k];
      if (!input || !input.name) continue;
      if (input.type === "checkbox") input.checked = !!v; else input.value = v;
    }
    $("#conf-out").textContent = pct(data.settings.confidence);
    renderSpecies(data.settings.alert_species);
    updatePushUi();
  } catch (e) { toast(e.message); }
}

$("#species-search").oninput = () => {
  if (!state.settings) return;
  state.settings.alert_species = selectedSpecies();
  renderSpecies(state.settings.alert_species);
};
$("#species").onchange = () => { state.settings.alert_species = selectedSpecies(); };
$("#btn-species-default").onclick = () => {
  state.settings.alert_species = [...state.defaults.alert_species];
  $("#species-search").value = "";
  renderSpecies(state.settings.alert_species);
};
form.elements.confidence.oninput = (e) => { $("#conf-out").textContent = pct(Number(e.target.value)); };

form.onsubmit = async (e) => {
  e.preventDefault();
  const body = { alert_species: selectedSpecies() };
  for (const el of form.elements) {
    if (!el.name) continue;
    if (el.type === "checkbox") body[el.name] = el.checked;
    else if (el.type === "number" || el.type === "range") body[el.name] = Number(el.value);
    else if (el.tagName === "SELECT") body[el.name] = el.value;
    else body[el.name] = el.value;
  }
  try {
    const r = await api("/api/settings", { method: "PUT", body });
    state.settings = r.settings;
    $("#save-msg").textContent = "Saved ✓";
    setTimeout(() => ($("#save-msg").textContent = ""), 2500);
  } catch (err) { $("#save-msg").textContent = err.message; }
};

// ---------- alert: flash + siren ----------
let audioCtx = null;
function unlockAudio() {
  if (!audioCtx) {
    const AC = window.AudioContext || window.webkitAudioContext;
    if (!AC) return;
    audioCtx = new AC();
    // iOS needs a sound started inside the tap to unlock audio
    const o = audioCtx.createOscillator(), g = audioCtx.createGain();
    g.gain.value = 0; o.connect(g).connect(audioCtx.destination); o.start(); o.stop(audioCtx.currentTime + 0.05);
  }
  if (audioCtx.state === "suspended") audioCtx.resume();
  $("#sound-hint").classList.add("hidden");
}
document.addEventListener("pointerdown", unlockAudio);
document.addEventListener("keydown", unlockAudio);

function siren(seconds) {
  if (!audioCtx || audioCtx.state !== "running") return null;
  const o = audioCtx.createOscillator(), g = audioCtx.createGain();
  o.type = "sawtooth";
  const t0 = audioCtx.currentTime;
  for (let t = 0; t < seconds; t += 1) {        // wail between 600 and 1400 Hz
    o.frequency.setValueAtTime(600, t0 + t);
    o.frequency.linearRampToValueAtTime(1400, t0 + t + 0.5);
    o.frequency.linearRampToValueAtTime(600, t0 + t + 1);
  }
  g.gain.value = 0.25;
  o.connect(g).connect(audioCtx.destination);
  o.start(); o.stop(t0 + seconds);
  return o;
}

// in-website alerts on/off, per device (localStorage), no Save needed
// website alerts on this device: flash / siren / banner, each on or off (localStorage, no Save needed)
const PAGE_ALERT_NAMES = { flash: "Flash", siren: "Siren sound", banner: "Banner" };
const pageAlertBoxes = document.querySelectorAll(".page-alert");
const pageAlert = (key) => (localStorage.getItem(`pageAlert.${key}`)
  ?? (localStorage.getItem("pageAlerts") === "off" ? "off" : "on")) !== "off";   // old single switch
function applyPageAlerts() {
  pageAlertBoxes.forEach((c) => { c.checked = pageAlert(c.dataset.key); });
  if (!pageAlert("siren")) { $("#sound-hint").classList.add("hidden"); stopSiren(); }
  if (!pageAlert("flash")) $("#alert").classList.add("hidden");
  if (!pageAlert("banner")) $("#motion-banner").classList.add("hidden");
  $("#btn-page-alerts-all").disabled = [...pageAlertBoxes].every((c) => c.checked);
}
pageAlertBoxes.forEach((c) => {
  c.onchange = () => {
    localStorage.setItem(`pageAlert.${c.dataset.key}`, c.checked ? "on" : "off");
    applyPageAlerts();
    toast(`${PAGE_ALERT_NAMES[c.dataset.key]} ${c.checked ? "on" : "off"} for this device`);
  };
});
$("#btn-page-alerts-all").onclick = () => {
  pageAlertBoxes.forEach((c) => localStorage.setItem(`pageAlert.${c.dataset.key}`, "on"));
  applyPageAlerts();
  toast("All website alerts on for this device");
};
function stopSiren() {
  if (state.sirenNode) try { state.sirenNode.stop(); } catch { /* already stopped */ }
  state.sirenNode = null;
}

function showAlert(ev) {
  if (pageAlert("siren")) {
    const seconds = Math.max(3, (state.settings && state.settings.deterrent_seconds) || 5);
    stopSiren();
    state.sirenNode = siren(seconds);
  }
  if (!pageAlert("flash")) {                // no flash: fall back to the banner (if that's on)
    if (pageAlert("banner")) showMotionBanner(ev, true);
    else if (navigator.vibrate && pageAlert("siren")) navigator.vibrate([300, 150, 300]);
    return;
  }
  $("#alert-label").textContent = ev.display_label;
  $("#alert-meta").textContent = describe(ev);
  const img = $("#alert-img");
  img.classList.toggle("hidden", !ev.snapshot_url);
  if (ev.snapshot_url) img.src = ev.snapshot_url;
  $("#alert").classList.remove("hidden");
  if (navigator.vibrate) navigator.vibrate([300, 150, 300, 150, 300]);
  clearTimeout(state.alertTimer);
  state.alertTimer = setTimeout(dismissAlert, 15000);
  $("#alert").dataset.id = ev.id;
}
function showMotionBanner(ev, urgent = false) {
  const b = $("#motion-banner");
  b.classList.toggle("close", urgent || ev.label === "Close motion");
  $("#motion-label").textContent = ev.display_label;
  $("#motion-meta").textContent = describe(ev);
  const img = $("#motion-img");
  img.classList.toggle("hidden", !ev.snapshot_url);
  if (ev.snapshot_url) img.src = ev.snapshot_url;
  b.dataset.id = ev.id;
  b.classList.remove("hidden");
  if (navigator.vibrate) navigator.vibrate(200);
  clearTimeout(b._timer);
  b._timer = setTimeout(() => b.classList.add("hidden"), 6000);
}
$("#motion-banner").onclick = () => {
  const b = $("#motion-banner"); b.classList.add("hidden"); location.hash = `#/event/${b.dataset.id}`;
};

function dismissAlert() {
  $("#alert").classList.add("hidden");
  stopSiren();
}
$("#alert-dismiss").onclick = (e) => { e.stopPropagation(); dismissAlert(); };
$("#alert").onclick = () => { const id = $("#alert").dataset.id; dismissAlert(); location.hash = `#/event/${id}`; };

// ---------- live updates (SSE) ----------
function connectLive() {
  const es = new EventSource("/api/live");
  es.onopen = () => { $("#conn").textContent = "live"; $("#conn").classList.add("on"); };
  es.onerror = () => { $("#conn").textContent = "offline"; $("#conn").classList.remove("on"); };
  es.addEventListener("event", (m) => {
    const msg = JSON.parse(m.data);
    const ev = msg.event;
    if (state.galleryLoaded && (!state.filter || state.filter === ev.label)) {
      $("#gallery").prepend(card(ev, true));
      state.total += 1; state.offset += 1;
      updateGalleryFooter();
    }
    if (msg.alert) showAlert(ev);           // flash / siren / banner, per this device's switches
    else if (!pageAlert("banner")) return;
    else if (msg.notify) showMotionBanner(ev);
    else toast(`Detected: ${ev.display_label}`);
  });
  es.addEventListener("ml", (m) => setMl(JSON.parse(m.data)));
  es.addEventListener("speciesnet", (m) => renderSn(JSON.parse(m.data)));
  es.addEventListener("pir", (m) => { const p = JSON.parse(m.data).pir; if (p) setPir(p); });
  es.addEventListener("update", (m) => {     // e.g. SpeciesNet refined a label
    const ev = JSON.parse(m.data).event;
    const old = document.querySelector(`.card[data-id="${ev.id}"]`);
    if (old) old.replaceWith(card(ev));
  });
  es.addEventListener("clips_cleared", () => { if (state.galleryLoaded) loadGallery(true); });
  es.addEventListener("events_cleared", () => { if (state.galleryLoaded) loadGallery(true); });
  es.addEventListener("deleted", (m) => {
    const id = JSON.parse(m.data).id;
    const old = document.querySelector(`.card[data-id="${id}"]`);
    if (old) { old.remove(); state.total -= 1; state.offset -= 1; updateGalleryFooter(); }
  });
}

// ---------- Web Push ----------
const pushSupported = () => "serviceWorker" in navigator && "PushManager" in window && "Notification" in window;

function b64ToBytes(b64) {
  const pad = "=".repeat((4 - (b64.length % 4)) % 4);
  const raw = atob((b64 + pad).replace(/-/g, "+").replace(/_/g, "/"));
  return Uint8Array.from(raw, (c) => c.charCodeAt(0));
}

async function updatePushUi() {
  const status = $("#push-status"), btn = $("#btn-push");
  if (!window.isSecureContext) {
    status.textContent = "Notifications need HTTPS (open https://group2.local:8443).";
    btn.disabled = true; return;
  }
  if (!pushSupported()) {
    const ios = /iPhone|iPad/.test(navigator.userAgent);
    status.textContent = ios ? "On iPhone: Share → Add to Home Screen, then open the app from the Home Screen (iOS 16.4+)."
      : "This browser does not support push notifications.";
    btn.disabled = true; return;
  }
  const reg = await navigator.serviceWorker.ready;
  const sub = await reg.pushManager.getSubscription();
  status.textContent = Notification.permission === "denied" ? "Notifications are blocked in the browser settings."
    : sub ? "Notifications are on for this device." : "Notifications are off for this device.";
  btn.textContent = sub ? "Disable notifications" : "Enable notifications";
  btn.disabled = Notification.permission === "denied";
}

$("#btn-push").onclick = async () => {
  try {
    const reg = await navigator.serviceWorker.ready;
    const existing = await reg.pushManager.getSubscription();
    if (existing) {
      await api("/api/push/unsubscribe", { method: "POST", body: { endpoint: existing.endpoint } });
      await existing.unsubscribe();
    } else {
      const perm = await Notification.requestPermission();      // must be inside the tap on iOS
      if (perm !== "granted") throw new Error("Permission not granted");
      const { key } = await api("/api/push/vapid-public-key");
      const sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: b64ToBytes(key) });
      await api("/api/push/subscribe", { method: "POST", body: sub.toJSON() });
      toast("Notifications enabled");
    }
  } catch (e) { toast(e.message, 4000); }
  updatePushUi();
};
$("#btn-push-test").onclick = async () => {
  try {
    const r = await api("/api/push/test", { method: "POST" });
    toast(`Sent to ${r.sent} device(s)` + (r.removed ? `, removed ${r.removed} expired` : ""));
  } catch (e) { toast(e.message); }
};

// ---------- start ----------
if ("serviceWorker" in navigator) {
  navigator.serviceWorker.register("/sw.js").catch((e) => console.warn("SW registration failed", e));
}
window.addEventListener("hashchange", route);
document.addEventListener("visibilitychange", () => setStream(!document.hidden && currentTab() === "live"));
api("/api/settings").then((d) => { state.settings = d.settings; state.species = d.species; state.defaults = d.defaults; }).catch(() => {});
route();
connectLive();
refreshStatus();
setInterval(refreshStatus, 3000);
applyPageAlerts();
