"use strict";

// The per-launch API token arrives in the URL fragment, which never leaves the window.
const TOKEN = new URLSearchParams(location.hash.slice(1)).get("t") || "";

const $ = (sel, root = document) => root.querySelector(sel);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const withToken = (url) => url + (url.includes("?") ? "&" : "?") + "t=" + encodeURIComponent(TOKEN);

async function api(path, { method = "GET", body } = {}) {
  const res = await fetch(path, {
    method,
    headers: { "X-App-Token": TOKEN, ...(body ? { "Content-Type": "application/json" } : {}) },
    body: body ? JSON.stringify(body) : undefined,
  });
  if (res.status === 409) { await route(); throw new Error("Not signed in"); }
  if (!res.ok) throw new Error((await res.text()) || res.statusText);
  return res.json();
}

let toastTimer;
function toast(msg, isErr = false) {
  const el = $("#toast");
  el.textContent = msg;
  el.classList.toggle("err", isErr);
  el.classList.remove("hidden");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.add("hidden"), 4000);
}

function show(view) {
  for (const id of ["loading", "login", "2fa", "main"]) {
    $("#view-" + id).classList.toggle("hidden", id !== view);
  }
}

// ---------------------------------------------------------------- routing

let pollTimer;
async function route() {
  const st = await api("/api/state");
  clearInterval(pollTimer);
  if (st.status === "starting") { show("loading"); setTimeout(route, 700); return; }
  if (st.status === "logged_out") {
    show("login");
    $("#login-form [data-error]").textContent = st.error || "";
    $("#login-form [name=username]").focus();
    return;
  }
  if (st.status === "needs_2fa") {
    show("2fa");
    $("#twofa-form [data-error]").textContent = st.error || "";
    $("#twofa-form [name=code]").focus();
    return;
  }
  show("main");
  await loadOverview();
  pollTimer = setInterval(() => loadOverview("1").catch(() => {}), 60_000);
}

async function submitForm(form, fn) {
  const btn = $("button[type=submit]", form);
  const err = $("[data-error]", form);
  btn.disabled = true; err.textContent = "";
  try {
    const res = await fn(Object.fromEntries(new FormData(form)));
    if (res.error) err.textContent = res.error;
    await route();
  } catch (e) {
    err.textContent = e.message;
  } finally {
    btn.disabled = false;
  }
}

$("#login-form").addEventListener("submit", (e) => {
  e.preventDefault();
  submitForm(e.target, (data) => api("/api/login", { method: "POST", body: data }));
});
$("#twofa-form").addEventListener("submit", (e) => {
  e.preventDefault();
  submitForm(e.target, (data) => api("/api/2fa", { method: "POST", body: data }));
});
$("#twofa-cancel").addEventListener("click", async () => {
  await api("/api/logout", { method: "POST" }); route();
});
$("#logout-btn").addEventListener("click", async () => {
  if (!confirm("Sign out and remove the saved login from this Mac?")) return;
  await api("/api/logout", { method: "POST" }); route();
});

// ---------------------------------------------------------------- tabs

let clipsLoaded = false;
document.querySelectorAll(".tab").forEach((tab) => tab.addEventListener("click", () => {
  document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("active", t === tab));
  for (const name of ["cameras", "clips"]) {
    $("#tab-" + name).classList.toggle("hidden", tab.dataset.tab !== name);
  }
  if (tab.dataset.tab === "clips" && !clipsLoaded) loadClips();
}));

$("#refresh-btn").addEventListener("click", async (e) => {
  e.target.disabled = true;
  try {
    await loadOverview("force");
    if (!$("#tab-clips").classList.contains("hidden")) await loadClips();
  } catch (err) { toast(err.message, true); }
  e.target.disabled = false;
});

// ---------------------------------------------------------------- cameras

let cameras = [];
const busy = new Set();

async function loadOverview(refresh = "") {
  const data = await api("/api/overview" + (refresh ? "?refresh=" + refresh : ""));
  cameras = data.cameras;
  renderSystems(data.systems);
  renderCameras();
  loadNightVision();
  const sel = $("#clip-camera"), cur = sel.value;
  sel.innerHTML = '<option value="">All cameras</option>' +
    cameras.map((c) => `<option ${c.name === cur ? "selected" : ""}>${esc(c.name)}</option>`).join("");
}

function renderSystems(systems) {
  $("#systems").innerHTML = systems.map((s) => `
    <div class="system-pill">
      <span class="name">${esc(s.name)}</span>
      <button class="${s.armed ? "armed" : "disarmed"}" data-system="${esc(s.name)}" data-armed="${s.armed}">
        ${s.armed ? "Armed" : "Disarmed"}
      </button>
    </div>`).join("");
}

$("#systems").addEventListener("click", async (e) => {
  const btn = e.target.closest("button[data-system]");
  if (!btn) return;
  const arm = btn.dataset.armed !== "true";
  btn.disabled = true; btn.textContent = arm ? "Arming…" : "Disarming…";
  try {
    await api(`/api/systems/${encodeURIComponent(btn.dataset.system)}/arm`, { method: "POST", body: { armed: arm } });
    await loadOverview();
    toast(`${btn.dataset.system} ${arm ? "armed" : "disarmed"}`);
  } catch (err) { toast(err.message, true); await loadOverview(); }
});

// Friendly names for Blink product types; unknown types are shown as-is.
const MODEL_NAMES = {
  owl: "Blink Mini",
  hawk: "Blink Mini 2",
  superior: "Wired Floodlight",
  catalina: "Outdoor / Indoor / XT",
  lotus: "Doorbell",
  doorbell: "Doorbell",
};

function renderCameras() {
  $("#no-cameras").classList.toggle("hidden", cameras.length > 0);
  $("#camera-grid").innerHTML = cameras.map((c) => {
    const chips = [];
    if (c.type) chips.push(`<span class="chip" title="Blink product type: ${esc(c.type)}">${esc(MODEL_NAMES[c.type] || c.type)}</span>`);
    if (c.motion) chips.push('<span class="chip motion">Motion</span>');
    if (c.battery) chips.push(`<span class="chip ${c.battery !== "ok" ? "warn" : ""}">Battery ${esc(c.battery)}</span>`);
    if (c.temperature_c != null) chips.push(`<span class="chip">${c.temperature_c}°C</span>`);
    if (c.wifi != null) chips.push(`<span class="chip">Wi-Fi ${esc(c.wifi)}/5</span>`);
    if (c.last_record) chips.push(`<span class="chip">Last clip ${esc(relTime(c.last_record))}</span>`);
    const img = c.has_thumbnail
      ? `<img src="${withToken(`/api/cameras/${c.id}/thumbnail?r=${c.thumb_rev}`)}" alt="" onerror="this.remove()">`
      : '<span class="muted">No image yet</span>';
    return `
      <div class="card" data-id="${c.id}">
        <div class="thumb" data-action="live">
          ${img}
          <div class="play">▶ LIVE VIEW</div>
          ${busy.has(c.id) ? '<div class="busy"><div class="spinner"></div></div>' : ""}
        </div>
        <div class="card-body">
          <div class="card-title">
            <span class="dot ${c.online ? "on" : "off"}" title="${c.online ? "Online" : "Offline"}"></span>
            <h3 title="${esc(c.name)}">${esc(c.name)}</h3>
            <span class="muted">${esc(c.system)}</span>
          </div>
          <div class="chips">${chips.join("")}</div>
          <div class="card-actions">
            <button data-action="live">Live view</button>
            <button data-action="snap" ${busy.has(c.id) ? "disabled" : ""}>New photo</button>
            <button data-action="motion" class="${c.armed ? "on" : ""}">Motion ${c.armed ? "on" : "off"}</button>
          </div>
          ${c.light_capable || c.nv_capable ? `
          <div class="card-actions">
            ${c.light_capable ? `<button data-action="light" class="${c.light_on ? "on" : ""}" ${busy.has("light" + c.id) ? "disabled" : ""}>Light ${c.light_on ? "on" : "off"}</button>` : ""}
            ${c.nv_capable ? nightVisionControl(c) : ""}
          </div>` : ""}
        </div>
      </div>`;
  }).join("");
}

// Night vision mode per camera id: "on" | "off" | "auto" | null (unknown). Loaded once per camera.
const nightVision = new Map();

function nightVisionControl(c) {
  const mode = nightVision.get(c.id);
  const loading = mode === undefined;
  const opt = (v, label) => `<option value="${v}" ${mode === v ? "selected" : ""}>${label}</option>`;
  return `
    <label class="nv">Night vision
      <select data-nv="${c.id}" ${loading || busy.has("nv" + c.id) ? "disabled" : ""}>
        ${loading ? "<option>…</option>" : ""}
        ${!loading && mode === null ? "<option selected disabled>Unknown</option>" : ""}
        ${opt("auto", "Auto")}${opt("on", "On")}${opt("off", "Off")}
      </select>
    </label>`;
}

async function loadNightVision() {
  const pending = cameras.filter((c) => c.nv_capable && !nightVision.has(c.id));
  await Promise.all(pending.map(async (c) => {
    try {
      nightVision.set(c.id, (await api(`/api/cameras/${c.id}/night-vision`)).mode);
    } catch (_) {
      nightVision.set(c.id, null);
    }
  }));
  if (pending.length) renderCameras();
}

$("#camera-grid").addEventListener("change", async (e) => {
  const sel = e.target.closest("select[data-nv]");
  if (!sel) return;
  const id = sel.dataset.nv, mode = sel.value, previous = nightVision.get(id);
  busy.add("nv" + id); nightVision.set(id, mode); renderCameras();
  try {
    await api(`/api/cameras/${id}/night-vision`, { method: "POST", body: { mode } });
    toast(`Night vision set to ${mode}`);
  } catch (err) {
    nightVision.set(id, previous);
    toast(err.message, true);
  }
  busy.delete("nv" + id); renderCameras();
});

$("#camera-grid").addEventListener("click", async (e) => {
  const el = e.target.closest("[data-action]");
  const card = e.target.closest(".card");
  if (!el || !card) return;
  const cam = cameras.find((c) => c.id === card.dataset.id);
  if (!cam) return;

  if (el.dataset.action === "live") return openLive(cam);

  if (el.dataset.action === "snap") {
    busy.add(cam.id); renderCameras();
    try {
      await api(`/api/cameras/${cam.id}/snap`, { method: "POST" });
      busy.delete(cam.id);
      await loadOverview();
    } catch (err) { toast(err.message, true); }
    busy.delete(cam.id); renderCameras();
  }

  if (el.dataset.action === "light") {
    const turnOn = !cam.light_on;
    busy.add("light" + cam.id); renderCameras();
    try {
      cam.light_on = (await api(`/api/cameras/${cam.id}/light`, { method: "POST", body: { on: turnOn } })).light_on;
      toast(`${cam.name}: light ${turnOn ? "on" : "off"}`);
    } catch (err) { toast(err.message, true); }
    busy.delete("light" + cam.id); renderCameras();
  }

  if (el.dataset.action === "motion") {
    el.disabled = true;
    try {
      await api(`/api/cameras/${cam.id}/motion`, { method: "POST", body: { enabled: !cam.armed } });
      await loadOverview();
    } catch (err) { toast(err.message, true); el.disabled = false; }
  }
});

// ---------------------------------------------------------------- clips

let clips = [];

async function loadClips() {
  clipsLoaded = true;
  $("#clip-list").innerHTML = '<div class="center-view" style="height:200px"><div class="spinner"></div></div>';
  try {
    clips = (await api("/api/clips?days=" + $("#clip-range").value)).clips;
    renderClips();
  } catch (err) {
    $("#clip-list").innerHTML = `<p class="error">${esc(err.message)}</p>`;
  }
}
$("#clip-range").addEventListener("change", loadClips);
$("#clip-camera").addEventListener("change", renderClips);

function renderClips() {
  const camFilter = $("#clip-camera").value;
  const list = clips.filter((c) => !camFilter || c.camera === camFilter);
  if (!list.length) { $("#clip-list").innerHTML = '<p class="muted">No clips in this period.</p>'; return; }
  const byDay = new Map();
  for (const c of list) {
    const day = new Date(c.created_at).toLocaleDateString(undefined, { weekday: "long", month: "short", day: "numeric" });
    if (!byDay.has(day)) byDay.set(day, []);
    byDay.get(day).push(c);
  }
  $("#clip-list").innerHTML = [...byDay].map(([day, items]) => `
    <div class="clip-day">${esc(day)}</div>
    <div class="clip-grid">
      ${items.map((c) => `
        <div class="clip ${c.watched === false ? "unwatched" : ""}" data-id="${esc(c.id)}">
          <div class="thumb">
            ${c.thumbnail ? `<img loading="lazy" src="${withToken("/api/clip-thumb?path=" + encodeURIComponent(c.thumbnail))}" alt="" onerror="this.remove()">` : ""}
            <div class="play">▶ PLAY</div>
          </div>
          <div class="meta">
            <span class="cam">${esc(c.camera)}</span>
            <span class="muted">${esc(new Date(c.created_at).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }))}</span>
          </div>
        </div>`).join("")}
    </div>`).join("");
}

$("#clip-list").addEventListener("click", (e) => {
  const el = e.target.closest(".clip");
  if (!el) return;
  const clip = clips.find((c) => c.id === el.dataset.id);
  if (clip) openClip(clip);
});

// ---------------------------------------------------------------- player

const video = $("#player");
let livePlayer = null;
let currentClip = null;

function setPlayerStatus(html) { $("#player-status").innerHTML = html; }

function openModal(title, live) {
  $("#modal-title").textContent = title;
  $("#modal-badge").classList.toggle("hidden", !live);
  $("#modal-save").classList.toggle("hidden", live);
  $("#modal").classList.remove("hidden");
}

function closeModal() {
  if (livePlayer) {
    try { livePlayer.pause(); livePlayer.unload(); livePlayer.detachMediaElement(); livePlayer.destroy(); } catch (_) {}
    livePlayer = null;
  }
  video.pause();
  video.removeAttribute("src");
  video.load();
  currentClip = null;
  setPlayerStatus("");
  $("#modal").classList.add("hidden");
}

function openLive(cam) {
  closeModal();
  openModal(cam.name, true);
  if (!window.mpegts || !mpegts.getFeatureList().mseLivePlayback) {
    setPlayerStatus("Live playback isn't supported in this window.");
    return;
  }
  setPlayerStatus('<div class="spinner"></div><div>Waking up the camera… this can take 5–15 seconds</div>');
  livePlayer = mpegts.createPlayer(
    { type: "mpegts", isLive: true, url: location.origin + withToken(`/api/cameras/${cam.id}/live`) },
    { enableWorker: false, lazyLoad: false, liveBufferLatencyChasing: true,
      liveBufferLatencyMaxLatency: 3, liveBufferLatencyMinRemain: 0.5, enableStashBuffer: false },
  );
  livePlayer.attachMediaElement(video);
  livePlayer.on(mpegts.Events.ERROR, (type, detail) => {
    setPlayerStatus(`Live view stopped (${esc(detail || type)}). The camera may be busy or asleep. Close and try again.`);
  });
  livePlayer.on(mpegts.Events.LOADING_COMPLETE, () => {
    setPlayerStatus("Live session ended. Blink limits live view length; close and reopen to continue.");
  });
  video.addEventListener("playing", () => setPlayerStatus(""), { once: true });
  livePlayer.load();
  livePlayer.play().catch(() => {});
}

function openClip(clip) {
  closeModal();
  currentClip = clip;
  openModal(`${clip.camera} · ${new Date(clip.created_at).toLocaleString()}`, false);
  setPlayerStatus('<div class="spinner"></div><div>Downloading clip…</div>');
  video.addEventListener("playing", () => setPlayerStatus(""), { once: true });
  video.addEventListener("error", () => setPlayerStatus("Couldn't play this clip."), { once: true });
  video.src = withToken("/api/clip?path=" + encodeURIComponent(clip.media));
  video.play().catch(() => {});
}

$("#modal-close").addEventListener("click", closeModal);
$("#modal").addEventListener("click", (e) => { if (e.target.id === "modal") closeModal(); });
document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeModal(); });

$("#modal-save").addEventListener("click", async (e) => {
  if (!currentClip) return;
  e.target.disabled = true;
  try {
    const res = await api("/api/clip/save", {
      method: "POST",
      body: { path: currentClip.media, camera: currentClip.camera, created_at: currentClip.created_at },
    });
    toast("Saved to " + res.saved_to);
  } catch (err) { toast(err.message, true); }
  e.target.disabled = false;
});

// ---------------------------------------------------------------- utils

function relTime(iso) {
  const t = new Date(iso).getTime();
  if (isNaN(t)) return iso;
  const s = Math.round((Date.now() - t) / 1000);
  if (s < 60) return "just now";
  if (s < 3600) return Math.round(s / 60) + "m ago";
  if (s < 86400) return Math.round(s / 3600) + "h ago";
  return Math.round(s / 86400) + "d ago";
}

route().catch((e) => { show("login"); $("#login-form [data-error]").textContent = e.message; });
