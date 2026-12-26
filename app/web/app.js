const STYLE_TAGS = [
  ["Photorealistic", "photorealistic, ultra detailed, natural skin texture"],
  ["Cinematic", "cinematic lighting, shallow depth of field, film grain"],
  ["Anime", "anime style, vibrant colors, crisp lineart"],
  ["Portrait", "studio portrait, sharp eyes, soft key light"],
  ["3D Render", "3D render, octane render, global illumination"],
  ["Oil Painting", "oil painting, expressive brushstrokes, canvas texture"],
  ["Golden Hour", "golden hour warm sunlight, soft shadows"],
];

let state = {
  ratio: "1:1",
  resTier: 1024,
  width: 1024,
  height: 1024,
  size: "1024x1024",
  mode: "turbo8",
  refs: [],       // [{filename, name}]
  presets: {},
  lastFile: null,
  lastSeed: null,
  compareActive: false,
  splitPct: 50,
  draftItems: [],
  selectedDraft: null,
  draftRenderedCount: 0,
  startEmptyStage: false,
};

const RATIO_MAP = {
  "1:1": [1, 1],
  "3:4": [3, 4],
  "4:3": [4, 3],
  "9:16": [9, 16],
  "16:9": [16, 9],
};

function round32(v) {
  return Math.max(256, Math.min(2048, Math.round(v / 32) * 32));
}

function calcDims(ratioKey, longSide) {
  const [rw, rh] = RATIO_MAP[ratioKey] || [1, 1];
  if (rw >= rh) {
    return [round32(longSide), round32((longSide * rh) / rw)];
  }
  return [round32((longSide * rw) / rh), round32(longSide)];
}

function applyResolution(w, h) {
  state.width = round32(w);
  state.height = round32(h);
  state.size = `${state.width}x${state.height}`;
  $("width-input").value = state.width;
  $("height-input").value = state.height;
  $("res-readout").textContent = `${state.width}×${state.height}`;
}

const $ = (id) => document.getElementById(id);

async function api(path, opts = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...opts,
  });
  return res.json();
}

// Text from files and folders on this computer goes into the page as text, never as HTML.
function esc(text) {
  return String(text ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

// A value as an argument inside an onclick attribute.
const arg = (value) => esc(JSON.stringify(value));

// Asks the computer for a folder. Where no folder window can open, the path can be typed.
async function askFolder(url) {
  let res = await api(url, { method: "POST", body: "{}" });
  if (!res.ok && res.can_type) {
    const path = prompt(res.error);
    res = path ? await api(url, { method: "POST", body: JSON.stringify({ path }) }) : { ok: false };
  }
  if (res.error) alert(res.error);
  return res;
}

function setStatus(msg) {
  $("dock-status").textContent = msg;
}

// --- Navigation ---
document.querySelectorAll(".rail-btn").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".rail-btn").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    const view = btn.dataset.view;
    document.querySelectorAll(".view").forEach((v) => v.classList.remove("active"));
    $(`view-${view}`).classList.add("active");
    if (view === "gallery") loadGallery();
    if (view === "library") loadLibrary();
    if (view === "models") loadModels();
    if (view === "logs") loadLogs();
    if (view === "settings") loadDiagnostics();
  });
});

// --- Style Chips ---
function renderStyleChips() {
  const wrap = $("style-chips");
  wrap.innerHTML = "";
  STYLE_TAGS.forEach(([label, tag]) => {
    const b = document.createElement("button");
    b.className = "chip";
    b.textContent = label;
    b.title = `Toggle: ${tag}`;
    b.onclick = () => {
      const box = $("prompt-input");
      let cur = box.value.trim();
      if (cur.toLowerCase().includes(tag.toLowerCase())) {
        cur = cur.replace(new RegExp(`,?\\s*${tag.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}`, "ig"), "").replace(/^,|\s*,$/g, "").trim();
        b.classList.remove("active");
      } else {
        cur = cur ? `${cur}, ${tag}` : tag;
        b.classList.add("active");
      }
      box.value = cur;
    };
    wrap.appendChild(b);
  });
}

// --- Ratio, Resolution Tier, WxH & Mode Pills ---
$("ratio-group").addEventListener("click", (e) => {
  const btn = e.target.closest(".chip");
  if (!btn) return;
  $("ratio-group").querySelectorAll(".chip").forEach((c) => c.classList.remove("active"));
  btn.classList.add("active");
  state.ratio = btn.textContent.trim();
  const [w, h] = calcDims(state.ratio, state.resTier);
  applyResolution(w, h);
  scheduleSessionSave();
});

$("res-tier").addEventListener("change", (e) => {
  state.resTier = Number(e.target.value) || 1024;
  const [w, h] = calcDims(state.ratio, state.resTier);
  applyResolution(w, h);
  scheduleSessionSave();
});

$("width-input").addEventListener("change", () => {
  applyResolution(Number($("width-input").value) || 1024, Number($("height-input").value) || 1024);
  scheduleSessionSave();
});
$("height-input").addEventListener("change", () => {
  applyResolution(Number($("width-input").value) || 1024, Number($("height-input").value) || 1024);
  scheduleSessionSave();
});

$("mode-group").addEventListener("click", (e) => {
  const btn = e.target.closest(".chip");
  if (!btn) return;
  $("mode-group").querySelectorAll(".chip").forEach((c) => c.classList.remove("active"));
  btn.classList.add("active");
  state.mode = btn.dataset.mode;
  if (state.mode === "turbo8") { $("steps-input").value = 8; $("cfg-input").value = 1.0; }
  else if (state.mode === "turbo4") { $("steps-input").value = 4; $("cfg-input").value = 1.0; }
  else { $("steps-input").value = 35; $("cfg-input").value = 5.0; }
});

$("denoise-input").addEventListener("input", (e) => {
  $("denoise-val").textContent = Number(e.target.value).toFixed(2);
});

// --- Load Config & Presets ---
async function loadConfig() {
  const data = await api("/api/config");
  const cfg = data.config || {};
  state.presets = data.presets || {};
  const lm = data.local_models || {};

  const uSel = $("model-select");
  uSel.innerHTML = (lm.diffusion_models || []).map((m) => `<option value="${esc(m)}">${esc(m)}</option>`).join("") || `<option value="">(None installed)</option>`;
  if (cfg.unet && lm.diffusion_models?.includes(cfg.unet)) uSel.value = cfg.unet;

  const cSel = $("clip-select");
  cSel.innerHTML = (lm.text_encoders || []).map((m) => `<option value="${esc(m)}">${esc(m)}</option>`).join("") || `<option value="">(None installed)</option>`;
  if (cfg.clip && lm.text_encoders?.includes(cfg.clip)) cSel.value = cfg.clip;

  refreshPresetDropdown();

  $("set-output").value = data.output_dir || "";
  $("set-captioner").value = cfg.captioner_engine || "joycaption";
  $("set-start-empty").checked = Boolean(cfg.start_empty_stage);
  state.startEmptyStage = Boolean(cfg.start_empty_stage);
  $("set-warm").checked = Boolean(cfg.keep_captioner_warm);
  $("set-clean-drafts").checked = cfg.auto_clean_drafts !== false;
  $("set-port").value = cfg.comfy_port || 8188;
  $("set-slug").checked = cfg.slug_naming !== false;
  $("set-clean").checked = cfg.auto_clean_inputs !== false;

  if (cfg.last_session) {
    const ls = cfg.last_session;
    if (ls.prompt) $("prompt-input").value = ls.prompt;
    if (ls.negative_prompt !== undefined) $("neg-input").value = ls.negative_prompt;
    if (ls.steps) $("steps-input").value = ls.steps;
    if (ls.cfg) $("cfg-input").value = ls.cfg;
    if (ls.denoise !== undefined) { $("denoise-input").value = ls.denoise; $("denoise-val").textContent = Number(ls.denoise).toFixed(2); }
    if (ls.size) {
      state.size = ls.size;
      $("ratio-group").querySelectorAll(".chip").forEach((c) => c.classList.toggle("active", c.dataset.size === ls.size));
    }
    if (ls.mode) {
      state.mode = ls.mode;
      $("mode-group").querySelectorAll(".chip").forEach((c) => c.classList.toggle("active", c.dataset.mode === ls.mode));
    }
  }
}

let saveTimer = null;
function scheduleSessionSave() {
  clearTimeout(saveTimer);
  saveTimer = setTimeout(() => {
    api("/api/config", {
      method: "POST",
      body: JSON.stringify({
        config: {
          last_session: {
            prompt: $("prompt-input").value,
            negative_prompt: $("neg-input").value,
            mode: state.mode,
            size: state.size,
            steps: Number($("steps-input").value) || 8,
            cfg: Number($("cfg-input").value) || 1.0,
            denoise: Number($("denoise-input").value) || 1.0,
          },
        },
      }),
    }).catch(() => {});
  }, 700);
}
["prompt-input", "neg-input", "steps-input", "cfg-input", "denoise-input"].forEach((id) => {
  $(id).addEventListener("input", scheduleSessionSave);
});

function refreshPresetDropdown() {
  const sel = $("preset-select");
  const names = Object.keys(state.presets).sort();
  sel.innerHTML = `<option value="">— Select preset —</option>` + names.map((n) => `<option value="${n}">${n}</option>`).join("");
}

$("preset-select").addEventListener("change", () => {
  const p = state.presets[$("preset-select").value];
  if (!p) return;
  $("prompt-input").value = p.prompt || "";
  $("neg-input").value = p.negative_prompt || "";
  if (p.steps) $("steps-input").value = p.steps;
  if (p.cfg) $("cfg-input").value = p.cfg;
  setStatus(`Loaded preset`);
});

$("btn-save-preset").onclick = async () => {
  const name = prompt("Enter preset name:");
  if (!name) return;
  const res = await api("/api/presets/save", {
    method: "POST",
    body: JSON.stringify({
      name,
      data: { prompt: $("prompt-input").value, negative_prompt: $("neg-input").value, steps: $("steps-input").value, cfg: $("cfg-input").value, size: state.size, mode: state.mode },
    }),
  });
  state.presets = res.presets || {};
  refreshPresetDropdown();
  setStatus(`Saved preset '${name}'`);
};

$("btn-del-preset").onclick = async () => {
  const name = $("preset-select").value;
  if (!name) return;
  const res = await api("/api/presets/delete", { method: "POST", body: JSON.stringify({ name }) });
  state.presets = res.presets || {};
  refreshPresetDropdown();
};

// --- Backend Start / Stop ---
$("btn-start").onclick = async () => {
  setStatus("Starting ComfyUI backend (~20s)...");
  const res = await api("/api/backend/start", { method: "POST", body: "{}" });
  if (!res.ok) alert(res.message);
};
$("btn-stop").onclick = async () => {
  await api("/api/backend/stop", { method: "POST", body: "{}" });
  setStatus("Backend stopped");
};
$("btn-quit").onclick = async () => {
  if (!confirm("Shut down Lumira and stop ComfyUI backend?")) return;
  await api("/api/shutdown", { method: "POST", body: "{}" });
  setStatus("Shutting down...");
  setTimeout(() => window.close(), 500);
};
$("btn-copy-prompt").onclick = async () => {
  try { await navigator.clipboard.writeText($("prompt-input").value); setStatus("Prompt copied!"); } catch {}
};
$("btn-reuse-seed").onclick = () => {
  if (state.lastSeed !== null) { $("seed-input").value = state.lastSeed; setStatus(`Seed set to ${state.lastSeed}`); }
};

// --- Reference Images & Drag-and-Drop ---
function renderRefs() {
  $("ref-count").textContent = `${state.refs.length}/4`;
  const strip = $("ref-strip");
  if (!state.refs.length) {
    strip.innerHTML = `<span class="muted small">Drop image or click + Add</span>`;
    return;
  }
  strip.innerHTML = state.refs.map((r, i) => `
    <div style="display:flex;flex-direction:column;align-items:center;gap:2px;">
      <div class="ref-thumb">
        <img src="/api/ref/${encodeURIComponent(r.filename)}" alt="${esc(r.name)}" />
        <button onclick="removeRef(${i})" title="Remove">×</button>
      </div>
      <span class="muted" style="font-size:9px;max-width:54px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;" title="${esc(r.name)}">${esc(r.label || r.name)}</span>
    </div>
  `).join("");
}

window.removeRef = (idx) => {
  state.refs.splice(idx, 1);
  renderRefs();
};

async function handleImageFile(file) {
  if (!file.type.startsWith("image/")) return;
  const reader = new FileReader();
  reader.onload = async () => {
    const res = await api("/api/upload_ref", {
      method: "POST",
      body: JSON.stringify({ name: file.name, data_url: reader.result }),
    });
    if (!res.ok) return;
    if (res.metadata && confirm(`'${file.name}' has embedded ComfyUI settings.\n\nOK = Restore Prompt/Seed/Steps/CFG\nCancel = Add as Reference Image (I2I)`)) {
      applyMetadata(res.metadata, file.name);
      return;
    }
    if (state.refs.length >= 4) { alert("Up to 4 reference images supported."); return; }
    state.refs.push({ filename: res.filename, name: file.name });
    renderRefs();
    setStatus(`Added ref: ${file.name}`);
  };
  reader.readAsDataURL(file);
}

function applyMetadata(meta, name) {
  if (meta.prompt) $("prompt-input").value = meta.prompt;
  if (meta.negative_prompt !== undefined) $("neg-input").value = meta.negative_prompt;
  if (meta.seed !== undefined) $("seed-input").value = meta.seed;
  if (meta.steps !== undefined) $("steps-input").value = meta.steps;
  if (meta.cfg !== undefined) $("cfg-input").value = meta.cfg;
  if (meta.denoise !== undefined) { $("denoise-input").value = meta.denoise; $("denoise-val").textContent = Number(meta.denoise).toFixed(2); }
  setStatus(`Restored settings from ${name}`);
}

$("btn-add-ref").onclick = () => $("ref-file-input").click();
$("btn-ref-lib").onclick = () => document.querySelector('.rail-btn[data-view="library"]').click();
$("ref-file-input").onchange = (e) => { [...e.target.files].forEach(handleImageFile); e.target.value = ""; };
$("btn-clear-ref").onclick = () => { state.refs = []; renderRefs(); };

// Full-window HTML5 Drag & Drop (rock-solid, zero crashes!)
let dragDepth = 0;
window.addEventListener("dragenter", (e) => { e.preventDefault(); dragDepth++; $("drop-overlay").classList.remove("hidden"); });
window.addEventListener("dragleave", (e) => { e.preventDefault(); dragDepth = Math.max(0, dragDepth - 1); if (!dragDepth) $("drop-overlay").classList.add("hidden"); });
window.addEventListener("dragover", (e) => e.preventDefault());
window.addEventListener("drop", (e) => {
  e.preventDefault(); dragDepth = 0; $("drop-overlay").classList.add("hidden");
  [...e.dataTransfer.files].forEach(handleImageFile);
});

// --- Extract Prompt (Offline Florence-2-large) & Offline Enhance ---
$("btn-extract").onclick = async () => {
  if (!state.refs.length) { alert("Add or drop a reference image first."); return; }
  const btn = $("btn-extract");
  btn.disabled = true;
  btn.textContent = "⏳ Extracting...";
  setStatus("Starting offline captioner (JoyCaption / Florence-2)...");
  const res = await api("/api/extract_prompt", { method: "POST", body: JSON.stringify({ ref_file: state.refs[0].filename }) });
  btn.disabled = false;
  btn.textContent = "🔍 Extract";
  if (res.ok) { $("prompt-input").value = res.prompt; setStatus(`Prompt extracted (${res.source})`); }
  else { alert(res.error || "Prompt extraction failed"); setStatus("Extract failed"); }
};

$("btn-enhance").onclick = async () => {
  const prompt = $("prompt-input").value.trim();
  if (!prompt) { setStatus("Type a short prompt first"); return; }
  $("btn-enhance").disabled = true;
  const res = await api("/api/enhance", { method: "POST", body: JSON.stringify({ prompt }) });
  $("btn-enhance").disabled = false;
  if (res.ok) { $("prompt-input").value = res.prompt; setStatus("Prompt enhanced (offline)"); }
  else { setStatus(res.error || "Enhance failed"); }
};

// --- Generate Single, Draft 4x & Cancel ---
async function submitGeneration(overrides = {}) {
  const res = await api("/api/generate", {
    method: "POST",
    body: JSON.stringify({
      prompt: $("prompt-input").value,
      negative_prompt: $("neg-input").value,
      mode: overrides.mode ?? state.mode,
      width: overrides.width ?? state.width,
      height: overrides.height ?? state.height,
      batch: overrides.batch ?? Number($("batch-select").value),
      steps: overrides.steps ?? Number($("steps-input").value),
      cfg: overrides.cfg ?? Number($("cfg-input").value),
      seed: overrides.seed ?? Number($("seed-input").value),
      denoise: overrides.denoise ?? Number($("denoise-input").value),
      unet: $("model-select").value,
      clip: $("clip-select").value,
      ref_files: overrides.ref_files ?? state.refs.map((r) => r.filename),
      is_draft: Boolean(overrides.is_draft),
    }),
  });
  if (!res.ok) setStatus(res.message || "Error");
  return res;
}

$("btn-generate").onclick = () => {
  $("draft-grid-wrap").classList.add("hidden");
  submitGeneration();
};

$("btn-draft4").onclick = async () => {
  const [dw, dh] = calcDims(state.ratio, 512);
  state.draftItems = [];
  state.selectedDraft = null;
  state.draftRenderedCount = 0;
  $("draft-grid").innerHTML = "";
  $("draft-actions").classList.add("hidden");
  $("stage-empty").classList.add("hidden");
  $("preview-img").classList.add("hidden");
  $("compare-wrap").classList.add("hidden");
  $("stage-actions").classList.add("hidden");
  $("draft-grid-wrap").classList.remove("hidden");
  setStatus(`Drafting 4 previews at ${dw}×${dh}...`);
  await submitGeneration({
    width: dw, height: dh, batch: 4, is_draft: true,
    steps: Math.min(8, Number($("steps-input").value) || 8),
    cfg: 1.0, mode: state.mode === "turbo4" ? "turbo4" : "turbo8",
    ref_files: [],
  });
};

function renderDraftGrid(items) {
  const grid = $("draft-grid");
  grid.innerHTML = items.map((it, idx) => `
    <div class="draft-card ${state.selectedDraft === idx ? "selected" : ""}" onclick="selectDraft(${idx})">
      <img src="/api/image/${encodeURIComponent(it.file)}" alt="Draft ${idx + 1}" />
      <div class="draft-badge">#${idx + 1} • seed ${it.seed}</div>
    </div>
  `).join("");
}

window.selectDraft = (idx) => {
  state.selectedDraft = idx;
  const it = state.draftItems[idx];
  renderDraftGrid(state.draftItems);
  $("draft-selected-lbl").textContent = `Selected #${idx + 1} (seed ${it.seed}) → Target ${state.width}×${state.height}`;
  $("draft-actions").classList.remove("hidden");
};

$("btn-draft-close").onclick = () => {
  $("draft-grid-wrap").classList.add("hidden");
  if (state.lastFile) showPreview(state.lastFile);
  else $("stage-empty").classList.remove("hidden");
};

async function cleanOtherDrafts(winnerFile) {
  if (!$("set-clean-drafts").checked) return;
  const rejects = state.draftItems.map((d) => d.file).filter((f) => f !== winnerFile);
  if (rejects.length) {
    await api("/api/draft/clean", { method: "POST", body: JSON.stringify({ files: rejects }) });
  }
}

$("btn-render-seed").onclick = async () => {
  if (state.selectedDraft === null) return;
  const it = state.draftItems[state.selectedDraft];
  await cleanOtherDrafts(it.file);
  $("draft-grid-wrap").classList.add("hidden");
  $("seed-input").value = it.seed;
  setStatus(`Rendering ${state.width}×${state.height} with seed ${it.seed}...`);
  await submitGeneration({ seed: it.seed, batch: 1, is_draft: false });
};

$("btn-render-i2i").onclick = async () => {
  if (state.selectedDraft === null) return;
  const it = state.draftItems[state.selectedDraft];
  const staged = await api("/api/stage_output_as_ref", { method: "POST", body: JSON.stringify({ name: it.file }) });
  if (!staged.ok) { alert(staged.error || "Could not stage draft image"); return; }
  await cleanOtherDrafts(it.file);
  $("draft-grid-wrap").classList.add("hidden");
  state.refs = [{ filename: staged.filename, name: it.file }];
  renderRefs();
  $("denoise-input").value = 0.55;
  $("denoise-val").textContent = "0.55";
  setStatus(`Refining ${state.width}×${state.height} (I2I Lock, denoise 0.55)...`);
  await submitGeneration({ seed: it.seed, batch: 1, denoise: 0.55, ref_files: [staged.filename], is_draft: false });
};

$("btn-cancel").onclick = () => api("/api/generate/cancel", { method: "POST", body: "{}" });

// --- Stage Preview & Wipe Compare ---
function showPreview(filename) {
  state.lastFile = filename;
  state.compareActive = false;
  $("compare-wrap").classList.add("hidden");
  $("stage-empty").classList.add("hidden");
  $("preview-img").src = `/api/image/${encodeURIComponent(filename)}?t=${Date.now()}`;
  $("preview-img").classList.remove("hidden");
  $("stage-actions").classList.remove("hidden");
}

$("btn-compare").onclick = () => {
  if (!state.refs.length || !state.lastFile) { alert("Need both a reference image and a generated image to compare."); return; }
  state.compareActive = !state.compareActive;
  if (state.compareActive) {
    $("cmp-before").src = `/api/ref/${encodeURIComponent(state.refs[0].filename)}`;
    $("cmp-after").src = `/api/image/${encodeURIComponent(state.lastFile)}`;
    $("preview-img").classList.add("hidden");
    $("compare-wrap").classList.remove("hidden");
  } else {
    $("compare-wrap").classList.add("hidden");
    $("preview-img").classList.remove("hidden");
  }
};

const cmpWrap = $("compare-wrap");
let cmpDragging = false;
function updateSplit(clientX) {
  const r = cmpWrap.getBoundingClientRect();
  const pct = Math.max(2, Math.min(98, ((clientX - r.left) / r.width) * 100));
  state.splitPct = pct;
  $("cmp-before-clip").style.clipPath = `inset(0 ${100 - pct}% 0 0)`;
  $("cmp-divider").style.left = `${pct}%`;
}
cmpWrap.addEventListener("pointerdown", (e) => { cmpDragging = true; updateSplit(e.clientX); });
window.addEventListener("pointermove", (e) => { if (cmpDragging) updateSplit(e.clientX); });
window.addEventListener("pointerup", () => { cmpDragging = false; });

$("btn-zoom").onclick = () => { if (state.lastFile) window.open(`/api/image/${encodeURIComponent(state.lastFile)}`, "_blank"); };
$("btn-open-out").onclick = () => api("/api/open_folder", { method: "POST", body: JSON.stringify({ which: "output" }) });
$("btn-upscale").onclick = async () => {
  if (!state.lastFile) return;
  setStatus("Starting 2× upscale...");
  const res = await api("/api/upscale", { method: "POST", body: JSON.stringify({ name: state.lastFile, scale: 0.5 }) });
  if (!res.ok) alert(res.message || "Upscale failed");
};

$("btn-variation").onclick = () => {
  $("draft-grid-wrap").classList.add("hidden");
  setStatus("Generating variation with new seed...");
  submitGeneration({ seed: -1, batch: 1, is_draft: false });
};

$("btn-clear-stage").onclick = () => {
  state.lastFile = null;
  state.compareActive = false;
  $("preview-img").src = "";
  $("preview-img").classList.add("hidden");
  $("compare-wrap").classList.add("hidden");
  $("mask-wrap").classList.add("hidden");
  $("draft-grid-wrap").classList.add("hidden");
  $("stage-actions").classList.add("hidden");
  $("stage-empty").classList.remove("hidden");
  setStatus("Stage cleared");
};

// --- Mask Brush Overlay (#5) ---
let maskDrawing = false;
const maskCanvas = $("mask-canvas");
const maskCtx = maskCanvas.getContext("2d");
let maskBgImg = null;
$("btn-mask-open").onclick = () => {
  const srcUrl = state.lastFile ? `/api/image/${encodeURIComponent(state.lastFile)}` : (state.refs[0] ? `/api/ref/${encodeURIComponent(state.refs[0].filename)}` : null);
  if (!srcUrl) { alert("Generate or add an image first."); return; }
  maskBgImg = new Image();
  maskBgImg.onload = () => {
    maskCanvas.width = maskBgImg.naturalWidth;
    maskCanvas.height = maskBgImg.naturalHeight;
    maskCtx.drawImage(maskBgImg, 0, 0);
    $("preview-img").classList.add("hidden");
    $("compare-wrap").classList.add("hidden");
    $("mask-wrap").classList.remove("hidden");
  };
  maskBgImg.src = srcUrl;
};
function paintMask(e) {
  if (!maskDrawing || !maskBgImg) return;
  const r = maskCanvas.getBoundingClientRect();
  const x = (e.clientX - r.left) * (maskCanvas.width / r.width);
  const y = (e.clientY - r.top) * (maskCanvas.height / r.height);
  maskCtx.fillStyle = "rgba(139, 92, 246, 0.55)";
  maskCtx.beginPath();
  maskCtx.arc(x, y, Number($("mask-brush").value), 0, Math.PI * 2);
  maskCtx.fill();
}
maskCanvas.addEventListener("pointerdown", (e) => { maskDrawing = true; paintMask(e); });
maskCanvas.addEventListener("pointermove", paintMask);
window.addEventListener("pointerup", () => { maskDrawing = false; });
$("btn-mask-clear").onclick = () => { if (maskBgImg) maskCtx.drawImage(maskBgImg, 0, 0); };
$("btn-mask-close").onclick = () => { $("mask-wrap").classList.add("hidden"); if (state.lastFile) $("preview-img").classList.remove("hidden"); };
$("btn-mask-save").onclick = async () => {
  const dataUrl = maskCanvas.toDataURL("image/png");
  const res = await api("/api/upload_ref", { method: "POST", body: JSON.stringify({ name: "masked_ref.png", data_url: dataUrl }) });
  if (res.ok) {
    state.refs = [{ filename: res.filename, name: "masked_ref.png" }];
    renderRefs();
    $("mask-wrap").classList.add("hidden");
    if (state.lastFile) $("preview-img").classList.remove("hidden");
    setStatus("Masked image added as reference");
  }
};

// --- Gallery View (with Favorites #6 & Multi-select) ---
let favOnlyFilter = false;
let galSelected = new Set();
let galCurrentFiles = [];

function updateGalBatchBar() {
  const count = galSelected.size;
  $("gal-sel-count").textContent = `${count} selected`;
  $("gal-batch-bar").classList.toggle("hidden", count === 0);
}

async function loadGallery() {
  const q = encodeURIComponent($("gallery-search").value.trim());
  const data = await api(`/api/gallery?q=${q}&fav=${favOnlyFilter ? "1" : "0"}`);
  const grid = $("gallery-grid");
  galCurrentFiles = data.files || [];
  const validNames = new Set(galCurrentFiles.map((f) => f.name));
  for (const name of [...galSelected]) {
    if (!validNames.has(name)) galSelected.delete(name);
  }
  updateGalBatchBar();
  if (!galCurrentFiles.length) {
    grid.innerHTML = `<div class="muted">${favOnlyFilter ? "No favorited images yet." : "No images found yet."}</div>`;
    return;
  }
  grid.innerHTML = galCurrentFiles.map((f) => {
    const sel = galSelected.has(f.name);
    const enc = encodeURIComponent(f.name);
    return `
    <div class="gal-card ${sel ? "selected" : ""}" data-name="${enc}">
      <input type="checkbox" class="gal-check" data-name="${enc}" ${sel ? "checked" : ""} title="Select image" />
      <img src="/api/image/${enc}" onclick="openFromGallery(${arg(f.name)})" loading="lazy" />
      <div class="gal-meta">
        <div class="gal-name" title="${esc(f.name)}">${esc(f.name)}</div>
        <div class="insp-btn-row">
          <button class="btn-mini ${f.favorite ? "purple" : ""}" onclick="toggleFav(${arg(f.name)})" title="Pin as favorite">${f.favorite ? "★" : "☆"}</button>
          <button class="btn-mini" onclick="restoreFromGallery(${arg(f.name)})">Prompt</button>
          <button class="btn-mini red" onclick="deleteFromGallery(${arg(f.name)})">Del</button>
        </div>
      </div>
    </div>
  `;
  }).join("");
  grid.querySelectorAll(".gal-check").forEach((chk) => {
    chk.addEventListener("click", (e) => e.stopPropagation());
    chk.addEventListener("change", () => {
      const name = decodeURIComponent(chk.dataset.name);
      if (chk.checked) galSelected.add(name);
      else galSelected.delete(name);
      const card = chk.closest(".gal-card");
      if (card) card.classList.toggle("selected", chk.checked);
      updateGalBatchBar();
    });
  });
}

$("btn-gal-sel-all").onclick = () => {
  galCurrentFiles.forEach((f) => galSelected.add(f.name));
  $("gallery-grid").querySelectorAll(".gal-card").forEach((c) => c.classList.add("selected"));
  $("gallery-grid").querySelectorAll(".gal-check").forEach((chk) => { chk.checked = true; });
  updateGalBatchBar();
};
$("btn-gal-sel-clear").onclick = () => {
  galSelected.clear();
  $("gallery-grid").querySelectorAll(".gal-card").forEach((c) => c.classList.remove("selected"));
  $("gallery-grid").querySelectorAll(".gal-check").forEach((chk) => { chk.checked = false; });
  updateGalBatchBar();
};
$("btn-gal-fav-sel").onclick = async () => {
  const names = [...galSelected];
  if (!names.length) return;
  const res = await api("/api/gallery/batch_favorite", { method: "POST", body: JSON.stringify({ names }) });
  if (res.ok) setStatus(`Favorited ${res.count} image(s)`);
  loadGallery();
};
$("btn-gal-del-sel").onclick = async () => {
  const names = [...galSelected];
  if (!names.length) return;
  if (!confirm(`Delete ${names.length} selected image(s)?`)) return;
  const res = await api("/api/gallery/batch_delete", { method: "POST", body: JSON.stringify({ names }) });
  galSelected.clear();
  updateGalBatchBar();
  if (res.ok) setStatus(`Deleted ${res.removed} image(s)`);
  loadGallery();
};
window.toggleFav = async (name) => {
  await api("/api/favorites/toggle", { method: "POST", body: JSON.stringify({ name }) });
  loadGallery();
};
$("btn-gallery-fav").onclick = () => {
  favOnlyFilter = !favOnlyFilter;
  $("btn-gallery-fav").classList.toggle("active", favOnlyFilter);
  loadGallery();
};
window.openFromGallery = (name) => {
  showPreview(name);
  document.querySelector('.rail-btn[data-view="studio"]').click();
};
window.restoreFromGallery = async (name) => {
  const res = await api("/api/metadata", { method: "POST", body: JSON.stringify({ name }) });
  if (res.ok) { applyMetadata(res.metadata, name); document.querySelector('.rail-btn[data-view="studio"]').click(); }
  else alert("No embedded metadata found.");
};
window.deleteFromGallery = async (name) => {
  if (!confirm(`Delete '${name}'?`)) return;
  await api("/api/delete_image", { method: "POST", body: JSON.stringify({ name }) });
  loadGallery();
};
$("gallery-search").addEventListener("input", loadGallery);
$("btn-gallery-refresh").onclick = loadGallery;
$("btn-gallery-folder").onclick = () => api("/api/open_folder", { method: "POST", body: JSON.stringify({ which: "output" }) });

// --- Models View ---
async function loadModels() {
  const data = await api("/api/models");
  const titles = { diffusion_models: "Diffusion Models", text_encoders: "Text Encoders", vae: "VAE", loras: "Turbo LoRAs", captioners: "Offline Captioners (Image → Prompt)", upscale_models: "Upscalers (2× / 4×)" };
  const list = $("models-list");
  let html = "";
  for (const cat of ["diffusion_models", "text_encoders", "vae", "loras", "captioners", "upscale_models"]) {
    const items = data.catalog?.[cat] || [];
    if (!items.length) continue;
    html += `<div class="model-cat">${titles[cat]}</div>`;
    items.forEach((it) => {
      const badge = it.installed ? `<span class="badge-ok" title="${esc(it.in_place)}">✓ ${it.in_place ? "Used from this computer" : "Installed"} (${it.installed_gb} GB)</span>` : (it.partial_gb ? `<span style="color:#fbbf24;font-size:11px;margin-left:8px;">⏸ ${it.partial_gb} GB partial</span>` : `<span class="muted small" style="margin-left:8px;">~${it.size_gb} GB</span>`);
      const act = it.in_place
        ? `<button class="btn-mini" onclick='deleteModel(${arg(it.category)}, ${arg(it.filename)}, true)'>Stop using</button>`
        : it.installed
        ? `<button class="btn-mini red" onclick='deleteModel(${arg(it.category)}, ${arg(it.filename)})'>Delete</button>`
        : `<button class="btn-mini purple" onclick='downloadModel(${arg(it)})'>${it.partial_gb ? "Resume" : "Download"}</button>`;
      html += `<div class="model-row"><div><div class="model-name">${esc(it.name)}${badge}</div><div class="model-desc">${esc(it.description)}</div></div><div>${act}</div></div>`;
    });
  }
  list.innerHTML = html;
}
window.downloadModel = async (item) => {
  await api("/api/models/download", { method: "POST", body: JSON.stringify({ items: [item] }) });
  $("dl-bar").classList.remove("hidden");
};
window.deleteModel = async (category, filename, inPlace) => {
  if (!confirm(inPlace ? `Stop using '${filename}'? The file itself stays on this computer.` : `Delete '${filename}'?`)) return;
  await api("/api/models/delete", { method: "POST", body: JSON.stringify({ category, filename }) });
  loadModels(); loadConfig();
};
$("btn-dl-pause").onclick = () => api("/api/models/pause", { method: "POST", body: "{}" });
$("btn-custom-dl").onclick = async () => {
  const url = $("custom-url").value.trim();
  if (!url.startsWith("http")) { alert("Enter a valid http/https URL."); return; }
  const category = $("custom-cat").value;
  const filename = $("custom-name").value.trim() || url.split("?")[0].split("/").pop();
  if (!filename) { alert("Could not detect filename."); return; }
  await api("/api/models/download", { method: "POST", body: JSON.stringify({ items: [{ id: filename, name: filename, filename, category, url }] }) });
  $("dl-bar").classList.remove("hidden");
  $("custom-url").value = "";
};
$("btn-models-folder").onclick = () => api("/api/open_folder", { method: "POST", body: JSON.stringify({ which: "models" }) });
$("btn-check-updates").onclick = async () => {
  const res = await api("/api/updates");
  if (res.ok) alert(`Releases found:\n${res.releases.join(", ")}\n\nLatest: ${res.latest}\nCurrent catalog: ${res.current}`);
  else alert(`Update check failed: ${res.error}`);
};

// --- Logs & Settings ---
async function loadLogs() {
  const res = await api("/api/logs");
  $("log-box").textContent = res.log || "";
  $("log-box").scrollTop = $("log-box").scrollHeight;
}
$("btn-logs-refresh").onclick = loadLogs;
$("btn-logs-folder").onclick = () => api("/api/open_folder", { method: "POST", body: JSON.stringify({ which: "logs" }) });

async function loadDiagnostics() {
  const d = await api("/api/diagnostics");
  const lines = [`Root: ${d.root}`, `Engine for this system (${d.system}): ${d.engine_ok ? "ready ✓" : "not installed yet"}`, `Engines on this drive: ${(d.engines || []).join(", ") || "none"}`, `Drive format: ${d.filesystem || "unknown"}`, ""];
  Object.entries(d.sizes_gb || {}).forEach(([k, v]) => lines.push(`${k.padEnd(10)} : ${v.toFixed(2)} GB`));
  $("diag-box").textContent = lines.join("\n");
}
$("btn-diag-refresh").onclick = loadDiagnostics;

$("btn-pick-output").onclick = async () => {
  const res = await askFolder("/api/pick_output_dir");
  if (res.ok) { $("set-output").value = res.output_dir; setStatus(`Output folder updated`); }
};
$("btn-clear-cache").onclick = async () => {
  if (!confirm("Clear isolated HF/Torch/Pip caches and temporary studio_ref_* files?")) return;
  const res = await api("/api/cache/clear", { method: "POST", body: "{}" });
  if (res.ok) { setStatus("Cache cleared"); loadDiagnostics(); }
};
$("btn-mirror-usb").onclick = async () => {
  const res = await askFolder("/api/mirror");
  if (res.ok) setStatus(`Copying Lumira to ${res.target}...`);
};
$("btn-backup-zip").onclick = async () => {
  setStatus("Exporting portable backup .zip...");
  const res = await api("/api/backup/export", { method: "POST", body: "{}" });
  if (res.ok) { setStatus(`Backup saved (${res.size_mb} MB)`); alert(`Backup created:\n${res.path}\n(${res.size_mb} MB)`); }
};
$("btn-save-settings").onclick = async () => {
  const startEmpty = $("set-start-empty").checked;
  state.startEmptyStage = startEmpty;
  await api("/api/config", {
    method: "POST",
    body: JSON.stringify({
      config: {
        captioner_engine: $("set-captioner").value,
        start_empty_stage: startEmpty,
        keep_captioner_warm: $("set-warm").checked,
        auto_clean_drafts: $("set-clean-drafts").checked,
        comfy_port: Number($("set-port").value) || 8188,
        slug_naming: $("set-slug").checked,
        auto_clean_inputs: $("set-clean").checked,
      },
    }),
  });
  setStatus("Settings saved");
};

// --- Live Polling Loop ---
let lastShownFile = null;
let initialPollDone = false;
let copyShown = false;
let lastDlError = null;
async function pollStatus() {
  try {
    const s = await api("/api/status");
    if (!initialPollDone) {
      initialPollDone = true;
      if (state.startEmptyStage && s.gen?.last_file && !s.gen?.active) {
        lastShownFile = s.gen.last_file;
      }
    }
    const online = s.comfy_online;
    $("status-dot").className = `dot ${online ? "online" : "offline"}`;
    $("status-text").textContent = online ? "ComfyUI Online" : "Offline";
    if (s.gpu) {
      $("pill-vram").textContent = `VRAM ${(s.gpu.used/1024).toFixed(1)}/${(s.gpu.total/1024).toFixed(0)} GB`;
      $("pill-gpu").textContent = `GPU ${s.gpu.util}% · ${s.gpu.temp}°C`;
    }
    if (s.ram) $("pill-ram").textContent = `RAM ${s.ram.used}/${s.ram.total} GB`;

    if (s.extract?.active && s.extract.text) {
      setStatus(s.extract.text);
    }

    if (s.gen?.is_draft && Array.isArray(s.gen.draft_items) && s.gen.draft_items.length > state.draftRenderedCount) {
      state.draftItems = s.gen.draft_items;
      state.draftRenderedCount = s.gen.draft_items.length;
      renderDraftGrid(state.draftItems);
    }

    if (s.gen?.active) {
      $("dock-progress").classList.remove("hidden");
      $("prog-fill").style.width = `${s.gen.progress}%`;
      $("prog-text").textContent = s.gen.text;
      $("btn-generate").disabled = true;
      $("btn-draft4").disabled = true;
    } else {
      $("btn-generate").disabled = false;
      $("btn-draft4").disabled = false;
      if (s.gen?.last_seed !== undefined && s.gen.last_seed !== null) state.lastSeed = s.gen.last_seed;
      if (s.gen?.text && s.gen.text !== "Ready") setStatus(s.gen.text);
      if (s.gen?.last_file && s.gen.last_file !== lastShownFile && !s.gen.is_draft) {
        lastShownFile = s.gen.last_file;
        showPreview(lastShownFile);
        $("dock-progress").classList.add("hidden");
      } else if (!s.gen?.active) {
        $("dock-progress").classList.add("hidden");
      }
    }

    if (s.copy?.active) { copyShown = true; setStatus(s.copy.text); }
    else if (copyShown) {
      copyShown = false;
      setStatus(s.copy.text);
      if (s.copy.error) alert(s.copy.error);
      loadModels(); loadConfig();
    }

    if (s.dl?.error && s.dl.error !== lastDlError) { $("dl-text").textContent = s.dl.text; setStatus(s.dl.text); }
    lastDlError = s.dl?.error || null;

    if (s.dl?.active) {
      $("dl-bar").classList.remove("hidden");
      $("dl-fill").style.width = `${s.dl.progress}%`;
      $("dl-text").textContent = s.dl.text;
      $("btn-dl-pause").classList.remove("hidden");
    } else if (!$("dl-bar").classList.contains("hidden") && s.dl?.progress === 100) {
      $("dl-fill").style.width = "100%";
      $("dl-text").textContent = s.dl.text;
      $("btn-dl-pause").classList.add("hidden");
      loadModels(); loadConfig();
    }
  } catch {}
}

// --- Asset Library (Characters / Clothing / Items / Environments) ---
let libCat = "all";
let libPendingSource = null; // {source: "output"|"refs"|"upload"|"edit", ...}
let libItemsCache = [];

async function loadLibrary() {
  const q = encodeURIComponent($("lib-search")?.value?.trim() || "");
  const data = await api(`/api/library?cat=${encodeURIComponent(libCat)}&q=${q}`);
  libItemsCache = data.items || [];
  const grid = $("library-grid");
  const icons = { characters: "👤", clothing: "👕", items: "🎒", environments: "🏞" };
  if (!libItemsCache.length) {
    grid.innerHTML = `<div class="muted">No saved assets in this category yet. Generate an image and click <strong>＋ Library</strong>, or click <strong>＋ Upload Image</strong>.</div>`;
    return;
  }
  grid.innerHTML = libItemsCache.map((it) => {
    const thumb = it.refs?.[0] ? `/api/library_img/${it.category}/${encodeURIComponent(it.id)}/${encodeURIComponent(it.refs[0])}` : "";
    const sheetBtn = it.category === "characters"
      ? `<button class="btn-mini" onclick='runSheet5(${arg(it.category)}, ${arg(it.id)})' title="Generate 5 consistent angles (front, 3/4 L/R, profile, full body)">5× Sheet</button>`
      : "";
    return `
      <div class="gal-card">
        ${thumb ? `<img src="${thumb}" alt="${esc(it.name)}" />` : ""}
        <div class="gal-meta">
          <div style="font-size:12px;font-weight:700;">${icons[it.category] || "◆"} ${esc(it.name)}</div>
          <div class="gal-name" title="${esc(it.description)}">${esc(it.description || "(no description)")}</div>
          <div class="insp-btn-row" style="flex-wrap:wrap;">
            <button class="btn-mini purple" onclick='useLibAsset(${arg(it.category)}, ${arg(it.id)})'>＋ Use</button>
            <button class="btn-mini" onclick='editLibAsset(${arg(it.category)}, ${arg(it.id)})'>Edit</button>
            ${sheetBtn}
            <button class="btn-mini red" onclick='delLibAsset(${arg(it.category)}, ${arg(it.id)})'>Del</button>
          </div>
        </div>
      </div>
    `;
  }).join("");
}

window.useLibAsset = async (category, id) => {
  const res = await api("/api/library/use", { method: "POST", body: JSON.stringify({ category, id }) });
  if (!res.ok) { alert(res.error || "Could not load asset"); return; }
  for (const r of (res.refs || [])) {
    if (state.refs.length < 4) state.refs.push({ ...r, label: res.name });
  }
  renderRefs();
  if (res.description) {
    const box = $("prompt-input");
    const cur = box.value.trim();
    if (!cur.toLowerCase().includes(res.description.toLowerCase())) {
      box.value = cur ? `${res.description}, ${cur}` : res.description;
    }
  }
  document.querySelector('.rail-btn[data-view="studio"]').click();
  setStatus(`Added ${res.name} (${res.category}) to scene`);
};

window.editLibAsset = (category, id) => {
  const it = libItemsCache.find((x) => x.category === category && x.id === id);
  if (!it) return;
  libPendingSource = { source: "edit", old_category: category, id };
  $("lib-modal-sub").textContent = `Editing: ${it.name}`;
  $("lib-name").value = it.name || "";
  $("lib-cat").value = category;
  $("lib-desc").value = it.description || "";
  $("btn-lib-confirm").textContent = "Save Changes";
  $("lib-modal").classList.remove("hidden");
};

window.runSheet5 = async (category, id) => {
  const res = await api("/api/library/sheet5", { method: "POST", body: JSON.stringify({ category, id }) });
  if (!res.ok) { alert(res.error || "Could not start 5-angle sheet"); return; }
  state.draftItems = [];
  state.selectedDraft = null;
  state.draftRenderedCount = 0;
  $("draft-grid").innerHTML = "";
  $("draft-actions").classList.add("hidden");
  $("stage-empty").classList.add("hidden");
  $("preview-img").classList.add("hidden");
  $("draft-grid-wrap").classList.remove("hidden");
  document.querySelector('.rail-btn[data-view="studio"]').click();
  setStatus("Generating 5-angle Character Sheet...");
};

window.delLibAsset = async (category, id) => {
  if (!confirm("Delete this asset from Library?")) return;
  await api("/api/library/delete", { method: "POST", body: JSON.stringify({ category, id }) });
  loadLibrary();
};

$("lib-search")?.addEventListener("input", loadLibrary);

$("lib-cat-group").addEventListener("click", (e) => {
  const btn = e.target.closest(".chip");
  if (!btn) return;
  $("lib-cat-group").querySelectorAll(".chip").forEach((c) => c.classList.remove("active"));
  btn.classList.add("active");
  libCat = btn.dataset.cat;
  loadLibrary();
});

function openLibModal(sourceObj, subtitle) {
  libPendingSource = sourceObj;
  $("lib-modal-sub").textContent = subtitle || "Reusable across scenes";
  $("lib-name").value = "";
  $("lib-desc").value = "";
  $("btn-lib-confirm").textContent = "Save Asset";
  $("lib-modal").classList.remove("hidden");
}
$("btn-save-asset").onclick = () => {
  if (!state.lastFile) { alert("Generate an image first."); return; }
  openLibModal({ source: "output", output_file: state.lastFile }, `Saving: ${state.lastFile}`);
};
$("btn-lib-save-refs").onclick = () => {
  if (!state.refs.length) { alert("Add reference image(s) in Create first."); return; }
  openLibModal({ source: "refs", ref_files: state.refs.map((r) => r.filename) }, `Saving ${state.refs.length} current reference image(s)`);
};
$("btn-lib-upload").onclick = () => $("lib-file-input").click();
$("lib-file-input").onchange = (e) => {
  const file = e.target.files?.[0];
  if (!file) return;
  const reader = new FileReader();
  reader.onload = () => openLibModal({ source: "upload", filename: file.name, data_url: reader.result }, `Uploading: ${file.name}`);
  reader.readAsDataURL(file);
  e.target.value = "";
};
$("btn-lib-describe").onclick = async () => {
  if (!libPendingSource || libPendingSource.source === "edit") { alert("Use Extract on the main screen for existing assets."); return; }
  const btn = $("btn-lib-describe");
  btn.disabled = true; btn.textContent = "⏳...";
  const res = await api("/api/library/describe", { method: "POST", body: JSON.stringify(libPendingSource) });
  btn.disabled = false; btn.textContent = "🔍 Describe";
  if (res.ok) $("lib-desc").value = res.description;
  else alert(res.error || "Could not describe image");
};
$("btn-lib-close").onclick = () => $("lib-modal").classList.add("hidden");
$("btn-lib-cancel").onclick = () => $("lib-modal").classList.add("hidden");
$("btn-lib-confirm").onclick = async () => {
  if (!libPendingSource) return;
  const name = $("lib-name").value.trim();
  if (!name) { alert("Enter a name for the asset."); return; }
  const endpoint = libPendingSource.source === "edit" ? "/api/library/update" : "/api/library/save";
  const res = await api(endpoint, {
    method: "POST",
    body: JSON.stringify({
      ...libPendingSource,
      name,
      category: $("lib-cat").value,
      description: $("lib-desc").value.trim(),
    }),
  });
  if (!res.ok) { alert(res.error || "Save failed"); return; }
  $("lib-modal").classList.add("hidden");
  setStatus(`Saved '${name}' (${$("lib-cat").value})`);
  loadLibrary();
};

// --- Setup / Download All Modal ---
let setupPlan = null;
let setupMode = "recommended";
let setupSelected = new Set();
let engineSelected = new Set();

async function openSetupModal() {
  $("setup-modal").classList.remove("hidden");
  $("setup-sys-info").textContent = "Checking your system...";
  $("setup-tier-label").textContent = "";
  $("setup-items-list").innerHTML = `<div class="setup-loading"><div class="spinner"></div><div>Inspecting GPU, VRAM, RAM, free disk space &amp; installed models...</div></div>`;
  try {
    const res = await fetch("/api/setup/plan");
    if (!res.ok) throw new Error(`HTTP ${res.status} — close this window and start Lumira again`);
    setupPlan = await res.json();
    const sys = setupPlan.system;
    $("setup-sys-info").textContent = `${sys.gpu_name} (${sys.vram_gb} GB VRAM)  •  ${sys.ram_gb} GB RAM  •  ${sys.free_disk_gb} GB free on drive`;
    $("setup-tier-label").textContent = sys.problem || `Recommended tier: ${sys.tier_label}`;
    setupMode = "recommended";
    setupSelected = new Set(setupPlan.items.filter((i) => i.recommended && !i.installed).map((i) => i.id));
    $("tab-setup-rec").classList.add("active");
    $("tab-setup-custom").classList.remove("active");
    renderSetupItems();
  } catch (err) {
    $("setup-sys-info").textContent = "Inspection failed";
    $("setup-items-list").innerHTML = `<div class="setup-loading" style="border-color:#fb7185;background:rgba(251,113,133,0.14);color:#fecdd3;"><div>⚠ ${err.message}</div></div>`;
  }
}

function renderSetupItems() {
  if (!setupPlan) return;
  const list = setupMode === "recommended" ? setupPlan.items.filter((i) => i.recommended) : setupPlan.items;
  const engines = Object.entries(setupPlan.engines);
  const engineRows = engines.filter(([, e]) => e.this_system || setupMode === "custom").map(([key, e]) => `
      <label class="setup-row ${e.installed ? "done" : ""}">
        <input type="checkbox" data-engine="${key}" ${e.this_system || engineSelected.has(key) ? "checked" : ""} ${e.this_system || e.installed ? "disabled" : ""} />
        <div class="setup-row-info">
          <div class="setup-row-title">Engine for ${e.label} ${e.installed ? `<span class="badge-ok">✓ Installed</span>` : ""}</div>
          <div class="setup-row-sub">${e.this_system ? "Python, ComfyUI and PyTorch, kept inside the Lumira folder." : `Add this to also use the same drive on ${e.label}.`}</div>
        </div>
      </label>`).join("");
  $("setup-items-list").innerHTML = engineRows + list.map((it) => {
    const checked = setupSelected.has(it.id) ? "checked" : "";
    const disabled = it.installed ? "disabled" : "";
    const status = it.installed ? `<span class="badge-ok">✓ Already installed</span>` : `<span class="muted small">${it.size_gb} GB</span>`;
    return `
      <label class="setup-row ${it.installed ? "done" : ""}">
        <input type="checkbox" ${checked} ${disabled} onchange="toggleSetupItem('${it.id}', this.checked)" />
        <div class="setup-row-info">
          <div class="setup-row-title">${it.name} ${status}</div>
          <div class="setup-row-sub">${it.description || ""}</div>
        </div>
      </label>
    `;
  }).join("");
  updateSetupTotal();
}

window.toggleSetupItem = (id, checked) => {
  if (checked) setupSelected.add(id);
  else setupSelected.delete(id);
  updateSetupTotal();
};

function updateSetupTotal() {
  if (!setupPlan) return;
  const total = setupPlan.items
    .filter((i) => setupSelected.has(i.id) && !i.installed)
    .reduce((acc, i) => acc + Number(i.size_gb || 0), 0);
  const extra = engineSelected.size || !setupPlan.engine_ready;
  if (extra) {
    $("setup-total-lbl").textContent = `Models: ${total.toFixed(2)} GB, plus the engine`;
    $("btn-setup-go").textContent = "Set Up";
    return;
  }
  $("setup-total-lbl").textContent = total > 0 ? `Total to download: ${total.toFixed(2)} GB (installed items skipped)` : "Everything selected is already installed! ✓";
  $("btn-setup-go").textContent = total > 0 ? `Download Missing (${total.toFixed(1)} GB)` : "All Ready ✓";
}

$("setup-items-list").addEventListener("change", (e) => {
  const key = e.target.dataset.engine;
  if (!key) return;
  e.target.checked ? engineSelected.add(key) : engineSelected.delete(key);
  updateSetupTotal();
});
$("tab-setup-rec").onclick = () => {
  setupMode = "recommended";
  setupSelected = new Set(setupPlan.items.filter((i) => i.recommended && !i.installed).map((i) => i.id));
  $("tab-setup-rec").classList.add("active");
  $("tab-setup-custom").classList.remove("active");
  renderSetupItems();
};
$("tab-setup-custom").onclick = () => {
  setupMode = "custom";
  $("tab-setup-custom").classList.add("active");
  $("tab-setup-rec").classList.remove("active");
  renderSetupItems();
};
$("btn-setup").onclick = openSetupModal;
$("btn-models-setup").onclick = openSetupModal;
$("btn-setup-close").onclick = () => $("setup-modal").classList.add("hidden");
$("btn-setup-cancel").onclick = () => $("setup-modal").classList.add("hidden");
$("btn-setup-go").onclick = async () => {
  const ids = [...setupSelected];
  const engines = [...engineSelected];
  if (!ids.length && !engines.length && setupPlan.engine_ready) { $("setup-modal").classList.add("hidden"); return; }
  const res = await api("/api/setup/run", { method: "POST", body: JSON.stringify({ ids, engines }) });
  engineSelected.clear();
  if (!res.ok) alert(res.message);
  $("setup-modal").classList.add("hidden");
  if (res.nothing_to_do) { setStatus(res.message); return; }
  document.querySelector('.rail-btn[data-view="models"]').click();
  $("dl-bar").classList.remove("hidden");
  setStatus(`Downloading ${res.count} missing item(s)...`);
};

// --- Models already on this computer ---
let scanSelected = new Set();
let scanTimer = null;

async function openScan() {
  $("setup-modal").classList.add("hidden");
  $("scan-modal").classList.remove("hidden");
  const s = await api("/api/scan");
  if (!s.active && !s.done) await startScan();
  else pollScan();
}
async function startScan() {
  scanSelected = new Set();
  await api("/api/scan/start", { method: "POST", body: "{}" });
  pollScan();
}
async function pollScan() {
  clearTimeout(scanTimer);
  const s = await api("/api/scan");
  $("scan-status").textContent = s.text;
  $("scan-folders").textContent = s.folders.length ? `Also searching: ${s.folders.join(", ")}` : "";
  $("btn-scan-start").disabled = s.active;
  if (s.active) {
    $("scan-list").innerHTML = `<div class="setup-loading"><div class="spinner"></div><div>Searching. Large files are checked in full, so this can take a few minutes.</div></div>`;
    scanTimer = setTimeout(pollScan, 700);
    return;
  }
  s.results.filter((r) => !r.installed).forEach((r) => scanSelected.add(r.id));
  renderScan(s.results);
}
function renderScan(results) {
  $("scan-list").innerHTML = results.map((r) => `
    <label class="setup-row ${r.installed ? "done" : ""}">
      <input type="checkbox" data-id="${esc(r.id)}" ${scanSelected.has(r.id) ? "checked" : ""} ${r.installed ? "disabled" : ""} />
      <div class="setup-row-info">
        <div class="setup-row-title">${esc(r.name)} ${r.installed ? `<span class="badge-ok">✓ Already in Lumira</span>` : `<span class="muted small">${(r.size_bytes / 1024 ** 3).toFixed(2)} GB</span>`}</div>
        <div class="setup-row-sub">${esc(r.source)}: ${esc(r.path)}</div>
      </div>
    </label>`).join("");
  const refresh = () => {
    const picked = results.filter((r) => scanSelected.has(r.id));
    $("btn-scan-copy").disabled = !picked.length;
    $("btn-scan-use").disabled = !picked.some((r) => r.can_use_in_place);
  };
  $("scan-list").querySelectorAll("input").forEach((box) => {
    box.onchange = () => { box.checked ? scanSelected.add(box.dataset.id) : scanSelected.delete(box.dataset.id); refresh(); };
  });
  refresh();
}
$("btn-scan").onclick = openScan;
$("btn-setup-scan").onclick = openScan;
$("btn-scan-start").onclick = startScan;
$("btn-scan-close").onclick = () => { api("/api/scan/stop", { method: "POST", body: "{}" }); $("scan-modal").classList.add("hidden"); };
$("btn-scan-folder").onclick = async () => {
  const res = await askFolder("/api/scan/folder");
  if (res.ok) startScan();
};
$("btn-scan-copy").onclick = async () => {
  const res = await api("/api/scan/copy", { method: "POST", body: JSON.stringify({ ids: [...scanSelected] }) });
  if (!res.ok) { alert(res.message); return; }
  $("scan-modal").classList.add("hidden");
  copyShown = true;  // a small copy can be done before the next status check
  setStatus("Copying models to Lumira...");
};
$("btn-scan-use").onclick = async () => {
  const res = await api("/api/scan/use", { method: "POST", body: JSON.stringify({ ids: [...scanSelected] }) });
  $("scan-modal").classList.add("hidden");
  setStatus(`Using ${res.count} model(s) from this computer`);
  loadModels(); loadConfig();
};

// Closing the window stops Lumira, so the drive can be ejected. A reload cancels it.
window.addEventListener("pagehide", () => navigator.sendBeacon("/api/closing"));

renderStyleChips();
loadConfig().finally(() => {
  // A fresh copy, or a computer whose engine is not on this drive yet, starts at Setup.
  api("/api/status").then((s) => { if (!s.engine_ready && !s.dl.active) openSetupModal(); }).catch(() => {});
  pollStatus();
  setInterval(pollStatus, 1800);
});
