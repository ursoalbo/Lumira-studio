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
  sceneFidelity: "strict",
  confirmDeleteLibrary: true,
  confirmDeleteGallery: true,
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

function toast(msg, kind = "info") {
  const wrap = $("toast-wrap");
  if (!wrap) { setStatus(msg); return; }
  const el = document.createElement("div");
  el.className = `toast ${kind}`;
  el.textContent = msg;
  wrap.appendChild(el);
  setTimeout(() => { el.remove(); }, 3400);
}

// --- Full-size Lightbox Viewer ---
let lbItems = [];
let lbIndex = 0;
function openLightbox(items, idx = 0) {
  lbItems = (items || []).filter((x) => x && x.url);
  if (!lbItems.length) return;
  lbIndex = Math.max(0, Math.min(lbItems.length - 1, idx));
  renderLightbox();
  $("lightbox-modal").classList.remove("hidden");
}
function renderLightbox() {
  const it = lbItems[lbIndex];
  if (!it) return;
  $("lb-img").src = it.url;
  $("lb-label").textContent = `${it.label || ""}  (${lbIndex + 1}/${lbItems.length})`;
  $("btn-lb-prev").style.display = lbItems.length > 1 ? "flex" : "none";
  $("btn-lb-next").style.display = lbItems.length > 1 ? "flex" : "none";
}
$("btn-lb-prev")?.addEventListener("click", () => { if (!lbItems.length) return; lbIndex = (lbIndex - 1 + lbItems.length) % lbItems.length; renderLightbox(); });
$("btn-lb-next")?.addEventListener("click", () => { if (!lbItems.length) return; lbIndex = (lbIndex + 1) % lbItems.length; renderLightbox(); });
$("btn-lb-close")?.addEventListener("click", () => $("lightbox-modal").classList.add("hidden"));
$("lightbox-modal")?.addEventListener("click", (e) => { if (e.target === $("lightbox-modal")) $("lightbox-modal").classList.add("hidden"); });

// --- Navigation ---
document.querySelectorAll(".rail-btn").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".rail-btn").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    const view = btn.dataset.view;
    document.querySelectorAll(".view").forEach((v) => v.classList.remove("active"));
    $(`view-${view}`).classList.add("active");
    if (view === "compose") loadCompose();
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
  $("set-confirm-del-lib").checked = cfg.confirm_delete_library !== false;
  state.confirmDeleteLibrary = cfg.confirm_delete_library !== false;
  $("set-confirm-del-gal").checked = cfg.confirm_delete_gallery !== false;
  state.confirmDeleteGallery = cfg.confirm_delete_gallery !== false;
  $("set-strip-meta").checked = Boolean(cfg.strip_metadata);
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
  if (!res.ok) toast(res.message, "err");
};
$("btn-stop").onclick = async () => {
  await api("/api/backend/stop", { method: "POST", body: "{}" });
  setStatus("Backend stopped");
};
function askConfirm(title, message, okLabel = "Confirm") {
  return new Promise((resolve) => {
    const modal = $("confirm-modal");
    $("confirm-modal-title").textContent = title;
    $("confirm-modal-msg").textContent = message;
    $("btn-confirm-ok").textContent = okLabel;
    modal.classList.remove("hidden");
    const done = (val) => {
      modal.classList.add("hidden");
      resolve(val);
    };
    $("btn-confirm-ok").onclick = () => done(true);
    $("btn-confirm-cancel").onclick = () => done(false);
    $("btn-confirm-close").onclick = () => done(false);
  });
}

$("btn-quit").onclick = async () => {
  if (!(await askConfirm("Quit Lumira?", "Shut down Lumira and stop the ComfyUI backend?", "Quit"))) return;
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
const ROLE_LABELS = {
  characters: "CHAR",
  scenes: "SCENE",
  clothing: "OUTFIT",
  items: "ITEM",
  environments: "ENV",
};

const ROLE_HINTS = {
  characters: "Uses ONLY face, hair & identity (ignores outfit, pose & background).",
  scenes: "Uses ONLY pose, action, camera angle & framing (replaces person).",
  clothing: "Uses ONLY the clothing/outfit (ignores person, pose & background).",
  items: "Uses ONLY the item/prop (ignores everything else).",
  environments: "Uses ONLY the background location & lighting (ignores any person).",
};

function orderRefsForQwen(items) {
  const filled = items.filter(Boolean);
  const roleOf = (r) => r.role || r.category || "";
  const sceneIdx = filled.findIndex((r) => roleOf(r) === "scenes");
  if (sceneIdx > 0) {
    const [scene] = filled.splice(sceneIdx, 1);
    filled.unshift(scene);
    return filled;
  }
  const envIdx = filled.findIndex((r) => roleOf(r) === "environments");
  if (sceneIdx === -1 && envIdx > 0) {
    const [env] = filled.splice(envIdx, 1);
    filled.unshift(env);
  }
  return filled;
}

function buildStrictRolePrompt(items, fid = "balanced", extra = "", blueprintMode = false) {
  const filled = items.filter(Boolean);
  if (!filled.length) return "";
  const roleOf = (r) => r.role || r.category || "";

  // Blueprint Mode: keep the Scene photo as a thumbnail ONLY — never send it to ComfyUI.
  // Send ONLY the Character (+ optional Clothing/Item/Env) + the ultra-detailed Scene Blueprint!
  const sceneOnly = filled.find((r) => roleOf(r) === "scenes");
  if (blueprintMode && sceneOnly) {
    const imgRefs = filled.filter((r) => roleOf(r) !== "scenes").map((r, i) => ({ r, num: i + 1 }));
    const charEntry = imgRefs.find(({ r }) => roleOf(r) === "characters");
    const envEntry = imgRefs.find(({ r }) => roleOf(r) === "environments");
    const parts = [];
    let bp = (sceneOnly.description || "").trim();
    if (bp && charEntry) {
      bp = bp.replace(/\bthe subject\b/gi, `the person from image ${charEntry.num}`);
    }
    if (charEntry) {
      const cn = charEntry.num;
      parts.push(`Photorealistic photo of the person from image ${cn} (preserving their exact face, eyes, hair, skin tone, and likeness; ignore their original outfit, props, pose, mirror, phone, and background from image ${cn}).`);
      if (bp) {
        parts.push(bp);
      } else {
        parts.push(`Place the person from image ${cn} into the scene "${sceneOnly.name || "described scene"}".`);
      }
    } else if (bp) {
      parts.push(bp);
    }
    for (const { r, num } of imgRefs) {
      const role = roleOf(r);
      const desc = (r.description || "").trim();
      const useDesc = r._useDesc !== undefined ? Boolean(r._useDesc) : false;
      if (role === "clothing") {
        parts.push(`Dress the person in only the clothing from image ${num}${desc && useDesc ? ` (${desc})` : ""}.`);
      } else if (role === "items") {
        parts.push(`Include the item from image ${num}${desc && useDesc ? ` (${desc})` : ""}.`);
      } else if (role === "environments") {
        parts.push(`Use only the background environment from image ${num}${desc && useDesc ? ` (${desc})` : ""}.`);
      }
    }
    if (envEntry && !bp.toLowerCase().includes("background")) {
      parts.push(`Set the scene in the background from image ${envEntry.num}.`);
    }
    if (extra && extra.trim()) parts.push(extra.trim());
    return parts.join(" ");
  }

  const active = orderRefsForQwen(items).map((r, i) => ({ r, num: i + 1 }));
  if (!active.length) return "";

  const charEntry = active.find(({ r }) => (r.role || r.category) === "characters");
  const sceneEntry = active.find(({ r }) => (r.role || r.category) === "scenes");
  const envEntry = active.find(({ r }) => (r.role || r.category) === "environments");
  const parts = [];

  if (sceneEntry && charEntry) {
    const sn = sceneEntry.num;
    const cn = charEntry.num;
    const bgClause = envEntry
      ? `Replace the background with the environment from image ${envEntry.num}.`
      : (fid === "strict"
        ? `Keep the exact pose, body position, camera angle, framing, props, lighting, and background of image ${sn}.`
        : (fid === "loose"
          ? `Use a similar pose and setting to image ${sn}.`
          : `Keep the pose, body position, camera angle, framing, and setting of image ${sn}, blending the lighting naturally.`));
    parts.push(`Replace the person in image ${sn} with the person from image ${cn}. Use the exact face, hair, and likeness of the person from image ${cn}. ${bgClause} Do not include any phones, mirrors, held objects, or the background from image ${cn}.`);
  } else if (charEntry) {
    parts.push(`Generate a photo of the person from image ${charEntry.num}, preserving their exact face, hair, and likeness.`);
  } else if (sceneEntry) {
    parts.push(`Recreate the pose, action, camera angle, and framing of image ${sceneEntry.num}${envEntry ? `, replacing the background with image ${envEntry.num}` : ""}.`);
  }

  for (const { r, num } of active) {
    const role = r.role || r.category;
    const desc = (r.description || "").trim();
    const useDesc = r._useDesc !== undefined ? Boolean(r._useDesc) : (role === "scenes" || active.length === 1);
    if (role === "characters" && desc && useDesc) {
      parts.push(`Character: ${desc}.`);
    } else if (role === "scenes" && desc && useDesc) {
      parts.push(`Scene: ${desc}.`);
    } else if (role === "clothing") {
      parts.push(`Dress the person in only the clothing from image ${num}${desc && useDesc ? ` (${desc})` : ""}.`);
    } else if (role === "items") {
      parts.push(`Include the item from image ${num}${desc && useDesc ? ` (${desc})` : ""}.`);
    } else if (role === "environments") {
      parts.push(`Use only the background environment from image ${num}${desc && useDesc ? ` (${desc})` : ""}.`);
    }
  }

  if (extra && extra.trim()) parts.push(extra.trim());
  return parts.join(" ");
}

function buildSceneCombinePrompt() {
  const hasScene = state.refs.some((r) => r.role === "scenes");
  const hasEnv = state.refs.some((r) => r.role === "environments");
  if (!hasScene && !hasEnv) return null;
  return buildStrictRolePrompt(state.refs, state.sceneFidelity || "balanced");
}

function renderRefs() {
  $("ref-count").textContent = `${state.refs.length}/4`;
  const hasScene = state.refs.some((r) => r.role === "scenes");
  const fidWrap = $("scene-fidelity-wrap");
  if (fidWrap) fidWrap.classList.toggle("hidden", !hasScene);
  const strip = $("ref-strip");
  if (!state.refs.length) {
    strip.innerHTML = `<span class="muted small">Drop image or click + Add</span>`;
    return;
  }
  strip.innerHTML = state.refs.map((r, i) => {
    const roleTag = r.role && ROLE_LABELS[r.role]
      ? `<span class="ref-role-badge role-${r.role}">${ROLE_LABELS[r.role]}</span>`
      : "";
    return `
    <div style="display:flex;flex-direction:column;align-items:center;gap:2px;">
      <div class="ref-thumb">
        <img src="/api/ref/${encodeURIComponent(r.filename)}" alt="${esc(r.name)}" />
        ${roleTag}
        <button onclick="removeRef(${i})" title="Remove">×</button>
      </div>
      <span class="muted" style="font-size:9px;max-width:54px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;" title="${esc(r.name)}">${esc(r.label || r.name)}</span>
    </div>
  `;
  }).join("");
}

$("scene-fidelity-group")?.addEventListener("click", (e) => {
  const btn = e.target.closest(".chip");
  if (!btn) return;
  $("scene-fidelity-group").querySelectorAll(".chip").forEach((c) => c.classList.remove("active"));
  btn.classList.add("active");
  state.sceneFidelity = btn.dataset.fid || "balanced";
  const combined = buildSceneCombinePrompt();
  if (combined) {
    $("prompt-input").value = combined;
    setStatus(`Scene fidelity: ${btn.textContent.trim()}`);
  }
});

window.removeRef = (idx) => {
  state.refs.splice(idx, 1);
  renderRefs();
};

let pendingDropMeta = null;
function openMetaModal(info) {
  pendingDropMeta = info;
  $("meta-modal-file").textContent = info.name;
  $("meta-modal-thumb").src = info.dataUrl || `/api/ref/${encodeURIComponent(info.filename)}`;
  const m = info.metadata || {};
  $("meta-modal-prompt").textContent = m.prompt || "(No prompt text found)";
  const pills = [];
  if (m.seed !== undefined) pills.push(`Seed ${m.seed}`);
  if (m.steps !== undefined) pills.push(`${m.steps} steps`);
  if (m.cfg !== undefined) pills.push(`CFG ${m.cfg}`);
  if (m.denoise !== undefined) pills.push(`Denoise ${Number(m.denoise).toFixed(2)}`);
  $("meta-modal-pills").innerHTML = pills.map((p) => `<span class="meta-pill">${esc(p)}</span>`).join("");
  $("meta-modal").classList.remove("hidden");
}
function closeMetaModal() {
  pendingDropMeta = null;
  $("meta-modal").classList.add("hidden");
}
$("btn-meta-close").onclick = closeMetaModal;
$("btn-meta-cancel").onclick = closeMetaModal;
$("btn-meta-restore").onclick = () => {
  if (!pendingDropMeta) return;
  applyMetadata(pendingDropMeta.metadata, pendingDropMeta.name);
  closeMetaModal();
};
$("btn-meta-ref").onclick = () => {
  if (!pendingDropMeta) return;
  if (state.refs.length >= 4) { toast("Up to 4 reference images supported.", "err"); closeMetaModal(); return; }
  state.refs.push({ filename: pendingDropMeta.filename, name: pendingDropMeta.name });
  renderRefs();
  setStatus(`Added ref: ${pendingDropMeta.name}`);
  closeMetaModal();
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
    if (res.metadata) {
      openMetaModal({ filename: res.filename, name: file.name, metadata: res.metadata, dataUrl: reader.result });
      return;
    }
    if (state.refs.length >= 4) { toast("Up to 4 reference images supported.", "err"); return; }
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
function isLibraryViewActive() {
  return $("view-library")?.classList.contains("active");
}
function nextNumericNameFrom(items) {
  const nums = new Set();
  for (const it of (items || [])) {
    const n = String(it.name || "").trim();
    if (/^\d+$/.test(n)) nums.add(Number(n));
  }
  let k = 1;
  while (nums.has(k)) k++;
  return String(k);
}

async function getNextAssetName(cat) {
  try {
    const data = await api(`/api/library?cat=${encodeURIComponent(cat)}`);
    return nextNumericNameFrom(data.items || []);
  } catch {
    return nextNumericNameFrom(libItemsCache.filter((x) => x.category === cat));
  }
}

function readFileAsDataURL(file) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result);
    reader.onerror = reject;
    reader.readAsDataURL(file);
  });
}

async function bulkAddToLibrary(files) {
  const imgs = [...files].filter((f) => f && f.type && f.type.startsWith("image/"));
  if (!imgs.length) return;
  const targetCat = (libCat && libCat !== "all") ? libCat : "scenes";
  let existingItems = [];
  try {
    const d = await api(`/api/library?cat=${encodeURIComponent(targetCat)}`);
    existingItems = d.items || [];
  } catch {}
  const usedNums = new Set(existingItems.map((it) => String(it.name || "").trim()).filter((n) => /^\d+$/.test(n)).map(Number));
  let counter = 1;
  let saved = 0;
  toast(`Adding ${imgs.length} image(s) to ${targetCat} & queuing descriptions...`, "info");
  for (const file of imgs) {
    while (usedNums.has(counter)) counter++;
    const name = String(counter);
    usedNums.add(counter);
    try {
      const dataUrl = await readFileAsDataURL(file);
      const res = await api("/api/library/save", {
        method: "POST",
        body: JSON.stringify({ source: "upload", filename: file.name, data_url: dataUrl, name, category: targetCat, description: "" }),
      });
      if (res.ok && res.item?.id) {
        saved++;
        await api("/api/library/enqueue_describe", {
          method: "POST",
          body: JSON.stringify({ category: targetCat, id: res.item.id }),
        });
      }
    } catch {}
  }
  compAllAssets = [];
  loadLibrary();
  toast(`Added ${saved} asset(s) to ${targetCat} — descriptions queued safely`, "ok");
}

function handleLibraryDrop(files) {
  const imgs = [...files].filter((f) => f && f.type && f.type.startsWith("image/"));
  if (!imgs.length) return;
  if (imgs.length > 1) {
    bulkAddToLibrary(imgs);
    return;
  }
  const file = imgs[0];
  const reader = new FileReader();
  reader.onload = () => {
    const targetCat = (typeof libCat === "string" && libCat !== "all") ? libCat : "characters";
    openLibModal({ source: "upload", filename: file.name, data_url: reader.result }, `Adding: ${file.name}`);
    $("lib-cat").value = targetCat;
    getNextAssetName(targetCat).then((nm) => { if (!$("lib-name").dataset.userEdited) $("lib-name").value = nm; });
  };
  reader.readAsDataURL(file);
}
let dragDepth = 0;
window.addEventListener("dragenter", (e) => {
  e.preventDefault();
  dragDepth++;
  const ov = $("drop-overlay");
  const titleEl = ov.querySelector(".drop-title");
  const subEl = ov.querySelector(".drop-sub");
  if (isLibraryViewActive()) {
    titleEl.textContent = "Drop image to save to Asset Library";
    subEl.textContent = libCat && libCat !== "all"
      ? `Will pre-select category: ${libCat}`
      : "Choose Character, Scene, Clothing, Item, or Environment";
  } else {
    titleEl.textContent = "Drop image to load";
    subEl.textContent = "Use as Reference (I2I) or restore embedded PNG prompt settings";
  }
  ov.classList.remove("hidden");
});
window.addEventListener("dragleave", (e) => {
  e.preventDefault();
  dragDepth = Math.max(0, dragDepth - 1);
  if (!dragDepth) $("drop-overlay").classList.add("hidden");
});
window.addEventListener("dragover", (e) => e.preventDefault());
window.addEventListener("drop", (e) => {
  e.preventDefault();
  dragDepth = 0;
  $("drop-overlay").classList.add("hidden");
  const files = [...e.dataTransfer.files].filter((f) => f.type.startsWith("image/"));
  if (!files.length) return;
  if (isLibraryViewActive()) {
    handleLibraryDrop(files);
  } else {
    files.forEach(handleImageFile);
  }
});

// --- Extract Prompt (Offline Florence-2-large) & Offline Enhance ---
$("btn-extract").onclick = async () => {
  if (!state.refs.length) { toast("Add or drop a reference image first.", "err"); return; }
  const btn = $("btn-extract");
  btn.disabled = true;
  btn.textContent = "⏳ Extracting...";
  setStatus("Starting offline captioner (JoyCaption / Florence-2)...");
  const res = await api("/api/extract_prompt", { method: "POST", body: JSON.stringify({ ref_file: state.refs[0].filename }) });
  btn.disabled = false;
  btn.textContent = "🔍 Extract";
  if (res.ok) { $("prompt-input").value = res.prompt; setStatus(`Prompt extracted (${res.source})`); }
  else { toast(res.error || "Prompt extraction failed", "err"); setStatus("Extract failed"); }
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
      use_empty_latent: Boolean(overrides.use_empty_latent),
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
  if (!staged.ok) { toast(staged.error || "Could not stage draft image", "err"); return; }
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
  if (!state.refs.length || !state.lastFile) { toast("Need both a reference image and a generated image to compare.", "err"); return; }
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
  if (!res.ok) toast(res.message || "Upscale failed", "err");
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
  if (!srcUrl) { toast("Generate or add an image first.", "err"); return; }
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
          <button class="btn-mini" onclick="openGalLightbox(${arg(f.name)})" title="Zoom full size">⤢</button>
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
  grid.querySelectorAll(".gal-card").forEach((card) => {
    card.addEventListener("contextmenu", (e) => {
      e.preventDefault();
      e.stopPropagation();
      const name = decodeURIComponent(card.dataset.name || "");
      if (name) openGalCtxMenu(e.clientX, e.clientY, name);
    });
  });
}

let ctxMenuFile = null;
function openGalCtxMenu(x, y, name) {
  ctxMenuFile = name;
  const menu = $("gal-ctx-menu");
  menu.classList.remove("hidden");
  const rect = menu.getBoundingClientRect();
  const left = Math.min(x, window.innerWidth - rect.width - 10);
  const top = Math.min(y, window.innerHeight - rect.height - 10);
  menu.style.left = `${Math.max(8, left)}px`;
  menu.style.top = `${Math.max(8, top)}px`;
}
function closeGalCtxMenu() {
  ctxMenuFile = null;
  $("gal-ctx-menu")?.classList.add("hidden");
}
$("gal-ctx-menu")?.addEventListener("click", (e) => {
  const btn = e.target.closest(".ctx-item");
  if (!btn || !ctxMenuFile) return;
  const name = ctxMenuFile;
  const action = btn.dataset.action;
  const cat = btn.dataset.cat;
  closeGalCtxMenu();
  if (action === "clean_copy") {
    window.location.href = `/api/image_clean/${encodeURIComponent(name)}`;
    toast(`Downloading clean copy of ${name}`, "ok");
    return;
  }
  openLibModal({ source: "output", output_file: name }, `Saving: ${name}`);
  $("lib-cat").value = cat;
});
window.addEventListener("click", closeGalCtxMenu);
window.addEventListener("scroll", closeGalCtxMenu, true);
window.addEventListener("keydown", (e) => { if (e.key === "Escape") closeGalCtxMenu(); });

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
let pendingDelGal = null; // { mode: "single"|"batch", name?, names? }
function closeDelGalModal() {
  pendingDelGal = null;
  $("del-gal-modal").classList.add("hidden");
}
async function execDelGal(target) {
  if (target.mode === "batch") {
    const res = await api("/api/gallery/batch_delete", { method: "POST", body: JSON.stringify({ names: target.names }) });
    galSelected.clear();
    updateGalBatchBar();
    if (res.ok) setStatus(`Deleted ${res.removed} image(s)`);
  } else {
    await api("/api/delete_image", { method: "POST", body: JSON.stringify({ name: target.name }) });
  }
  loadGallery();
}
function promptDelGal(target, subtitle) {
  if (!state.confirmDeleteGallery) { execDelGal(target); return; }
  pendingDelGal = target;
  $("del-gal-sub").textContent = subtitle;
  $("del-gal-dont-ask").checked = false;
  $("del-gal-modal").classList.remove("hidden");
}
$("btn-del-gal-close").onclick = closeDelGalModal;
$("btn-del-gal-cancel").onclick = closeDelGalModal;
$("btn-del-gal-confirm").onclick = async () => {
  if (!pendingDelGal) return;
  const target = pendingDelGal;
  if ($("del-gal-dont-ask").checked) {
    state.confirmDeleteGallery = false;
    $("set-confirm-del-gal").checked = false;
    api("/api/config", { method: "POST", body: JSON.stringify({ config: { confirm_delete_gallery: false } }) }).catch(() => {});
  }
  closeDelGalModal();
  await execDelGal(target);
};

$("btn-gal-del-sel").onclick = async () => {
  const names = [...galSelected];
  if (!names.length) return;
  promptDelGal({ mode: "batch", names }, `Permanently delete ${names.length} selected image(s) from Gallery?`);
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
window.openGalLightbox = (name) => {
  const items = (galCurrentFiles || []).map((f) => ({ label: f.name, url: `/api/image/${encodeURIComponent(f.name)}` }));
  const idx = items.findIndex((x) => x.label === name);
  openLightbox(items, idx >= 0 ? idx : 0);
};
window.restoreFromGallery = async (name) => {
  const res = await api("/api/metadata", { method: "POST", body: JSON.stringify({ name }) });
  if (res.ok) { applyMetadata(res.metadata, name); document.querySelector('.rail-btn[data-view="studio"]').click(); }
  else toast("No embedded metadata found.", "info");
};
window.deleteFromGallery = async (name) => {
  promptDelGal({ mode: "single", name }, `Permanently delete '${name}' from Gallery?`);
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
  const msg = inPlace ? `Stop using '${filename}'? The file itself stays on this computer.` : `Delete '${filename}'?`;
  if (!(await askConfirm(inPlace ? "Remove Model Link?" : "Delete Model?", msg, inPlace ? "Remove" : "Delete"))) return;
  await api("/api/models/delete", { method: "POST", body: JSON.stringify({ category, filename }) });
  loadModels(); loadConfig();
};
$("btn-dl-pause").onclick = () => api("/api/models/pause", { method: "POST", body: "{}" });
$("btn-custom-dl").onclick = async () => {
  const url = $("custom-url").value.trim();
  if (!url.startsWith("http")) { toast("Enter a valid http/https URL.", "err"); return; }
  const category = $("custom-cat").value;
  const filename = $("custom-name").value.trim() || url.split("?")[0].split("/").pop();
  if (!filename) { toast("Could not detect filename.", "err"); return; }
  await api("/api/models/download", { method: "POST", body: JSON.stringify({ items: [{ id: filename, name: filename, filename, category, url }] }) });
  $("dl-bar").classList.remove("hidden");
  $("custom-url").value = "";
};
$("btn-models-folder").onclick = () => api("/api/open_folder", { method: "POST", body: JSON.stringify({ which: "models" }) });
$("btn-check-updates").onclick = async () => {
  const res = await api("/api/updates");
  if (res.ok) toast(`Latest: ${res.latest} (current: ${res.current})`, "info");
  else toast(`Update check failed: ${res.error}`, "err");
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
  const lines = [
    `Root: ${d.root}`,
    `GPU: ${d.gpu_name || "Unknown"} (${d.gpu_vendor || "none"}${d.gpu_driver ? ` • ${d.gpu_driver}` : ""})`,
    `Engine for this system (${d.system}): ${d.engine_ok ? "ready ✓" : "not installed yet"}`,
    `Engines on this drive: ${(d.engines || []).join(", ") || "none"}`,
    `Drive format: ${d.filesystem || "unknown"}`,
  ];
  if (d.hsa_override) lines.push(`HSA_OVERRIDE_GFX_VERSION: ${d.hsa_override} (auto)`);
  if (d.hip_visible_devices) lines.push(`HIP_VISIBLE_DEVICES: ${d.hip_visible_devices} (discrete GPU pinned)`);
  if (d.group_warning) lines.push(`⚠ ${d.group_warning}`);
  lines.push("");
  Object.entries(d.sizes_gb || {}).forEach(([k, v]) => lines.push(`${k.padEnd(10)} : ${v.toFixed(2)} GB`));
  if (d.library_mb) {
    lines.push("", "--- Library Breakdown ---");
    Object.entries(d.library_mb).forEach(([k, v]) => lines.push(`${k.padEnd(14)} : ${v >= 1024 ? (v / 1024).toFixed(2) + " GB" : v.toFixed(1) + " MB"}`));
  }
  $("diag-box").textContent = lines.join("\n");
}
$("btn-diag-refresh").onclick = loadDiagnostics;

$("btn-pick-output").onclick = async () => {
  const res = await askFolder("/api/pick_output_dir");
  if (res.ok) { $("set-output").value = res.output_dir; setStatus(`Output folder updated`); }
};
$("btn-clear-cache").onclick = async () => {
  if (!(await askConfirm("Clear Cache?", "Delete isolated HF/Torch/Pip caches and temporary studio_ref_* files?", "Clear Cache"))) return;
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
  if (res.ok) { setStatus(`Backup saved (${res.size_mb} MB)`); toast(`Backup created (${res.size_mb} MB)`, "ok"); }
};
$("btn-save-settings").onclick = async () => {
  const startEmpty = $("set-start-empty").checked;
  const confirmDelLib = $("set-confirm-del-lib").checked;
  const confirmDelGal = $("set-confirm-del-gal").checked;
  state.startEmptyStage = startEmpty;
  state.confirmDeleteLibrary = confirmDelLib;
  state.confirmDeleteGallery = confirmDelGal;
  await api("/api/config", {
    method: "POST",
    body: JSON.stringify({
      config: {
        captioner_engine: $("set-captioner").value,
        start_empty_stage: startEmpty,
        confirm_delete_library: confirmDelLib,
        confirm_delete_gallery: confirmDelGal,
        strip_metadata: $("set-strip-meta").checked,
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

// --- NUKE EVERYTHING (5-second countdown confirmation) ---
let nukeTimer = null;
function closeNukeModal() {
  if (nukeTimer) { clearInterval(nukeTimer); nukeTimer = null; }
  $("nuke-modal").classList.add("hidden");
}
$("nuke-include-lib")?.addEventListener("change", (e) => {
  $("nuke-safe-note").innerHTML = e.target.checked
    ? `Models and presets will <strong>not</strong> be deleted. <strong style="color:#fb7185;">Asset Library WILL be wiped.</strong>`
    : `Models, presets, and Asset Library items will <strong>not</strong> be deleted.`;
});
$("btn-nuke-open").onclick = () => {
  if (nukeTimer) clearInterval(nukeTimer);
  $("nuke-include-lib").checked = false;
  $("nuke-safe-note").innerHTML = `Models, presets, and Asset Library items will <strong>not</strong> be deleted.`;
  let remaining = 5;
  const btn = $("btn-nuke-confirm");
  btn.disabled = true;
  btn.textContent = `Delete Everything (${remaining})`;
  $("nuke-modal").classList.remove("hidden");
  nukeTimer = setInterval(() => {
    remaining--;
    if (remaining <= 0) {
      clearInterval(nukeTimer);
      nukeTimer = null;
      btn.disabled = false;
      btn.textContent = "Delete Everything";
    } else {
      btn.textContent = `Delete Everything (${remaining})`;
    }
  }, 1000);
};
$("btn-nuke-close").onclick = closeNukeModal;
$("btn-nuke-cancel").onclick = closeNukeModal;
$("btn-nuke-confirm").onclick = async () => {
  const btn = $("btn-nuke-confirm");
  const includeLib = Boolean($("nuke-include-lib").checked);
  btn.disabled = true;
  btn.textContent = "Deleting...";
  const res = await api("/api/nuke", { method: "POST", body: JSON.stringify({ include_library: includeLib }) });
  closeNukeModal();
  if (res.ok) {
    state.lastFile = null;
    state.refs = [];
    renderRefs();
    galSelected.clear();
    updateGalBatchBar();
    $("preview-img").src = "";
    $("preview-img").classList.add("hidden");
    $("compare-wrap").classList.add("hidden");
    $("mask-wrap").classList.add("hidden");
    $("draft-grid-wrap").classList.add("hidden");
    $("stage-actions").classList.add("hidden");
    $("stage-empty").classList.remove("hidden");
    if (includeLib) {
      for (let i = 0; i < 4; i++) compSlots[i] = null;
      compAllAssets = [];
      renderComposeSlots();
      loadLibrary();
    }
    setStatus(includeLib ? `Nuked ${res.removed} creation(s) & ${res.library_removed || 0} library asset(s)` : `Nuked ${res.removed} creation(s)`);
    loadGallery();
  } else {
    toast(res.error || "Failed to delete creations", "err");
  }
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
      if (s.copy.error) toast(s.copy.error, "err");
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

// --- Compose Tab (4-Slot Strict-Role Library Combiner) ---
const compSlots = [null, null, null, null];
let compFidelity = "strict";
let compBlueprintMode = true;
let compActiveSlot = 0;
let compPickerCat = "all";
let compAllAssets = [];

async function loadCompose() {
  try {
    const data = await api("/api/library?cat=all");
    compAllAssets = data.items || [];
  } catch { compAllAssets = []; }
  renderComposeSlots();
}

function renderComposeSlots() {
  const wrap = $("comp-slots");
  if (!wrap) return;
  const icons = { characters: "👤", scenes: "🎬", clothing: "👕", items: "🎒", environments: "🏞" };
  wrap.innerHTML = compSlots.map((slot, idx) => {
    if (!slot) {
      return `
        <div class="comp-slot">
          <div class="comp-slot-head">
            <span class="comp-slot-num">Image ${idx + 1}</span>
            <span class="muted small">Empty</span>
          </div>
          <div class="comp-slot-thumb" onclick="openCompPicker(${idx})">
            <div class="comp-slot-empty">＋<br/>Pick Library Asset</div>
          </div>
          <div class="comp-slot-name muted">No asset selected</div>
          <div class="comp-slot-rule muted">Pick a Character, Scene, Clothing, Item, or Environment.</div>
          <button class="btn-mini purple" onclick="openCompPicker(${idx})">＋ Choose Asset</button>
        </div>
      `;
    }
    const selectedRef = slot._selectedRef || slot.refs?.[0] || "";
    const thumb = selectedRef ? `/api/library_img/${slot.category}/${encodeURIComponent(slot.id)}/${encodeURIComponent(selectedRef)}` : "";
    const sheetEntries = slot.category === "characters" && slot.sheet ? Object.entries(slot.sheet) : [];
    const angleSelect = sheetEntries.length
      ? `<select style="font-size:11px;padding:3px 6px;" onchange="setCompSlotRef(${idx}, this.value)" title="Pick a specific 5× Sheet angle">
           <option value="${esc(slot.refs?.[0] || "")}" ${selectedRef === (slot.refs?.[0] || "") ? "selected" : ""}>Angle: Primary</option>
           ${sheetEntries.map(([k, fn]) => `<option value="${esc(fn)}" ${selectedRef === fn ? "selected" : ""}>Angle: ${esc(k.replace(/_/g, " "))}</option>`).join("")}
         </select>`
      : "";
    return `
      <div class="comp-slot filled">
        <div class="comp-slot-head">
          <span class="comp-slot-num">Image ${idx + 1}</span>
          <span class="ref-role-badge role-${slot.category}" style="position:static;">${ROLE_LABELS[slot.category] || slot.category}</span>
        </div>
        <div class="comp-slot-thumb" onclick="openCompPicker(${idx})" title="Click to change asset">
          ${thumb ? `<img src="${thumb}" alt="${esc(slot.name)}" />` : ""}
        </div>
        <div class="comp-slot-name" title="${esc(slot.name)}">${icons[slot.category] || "◆"} ${esc(slot.name)}</div>
        ${angleSelect}
        <div class="comp-slot-rule">${esc(ROLE_HINTS[slot.category] || "")}</div>
        <label class="chk" style="margin:0;font-size:11px;${slot.description ? "" : "opacity:0.45;"}" title="Include this asset's saved text description in the prompt (off by default for Characters so old backgrounds don't leak into Scenes)">
          <input type="checkbox" ${slot._useDesc ? "checked" : ""} ${slot.description ? "" : "disabled"} onchange="toggleCompUseDesc(${idx}, this.checked)" />
          <span>Use text description</span>
        </label>
        <div class="insp-btn-row">
          <button class="btn-mini" style="flex:1;" onclick="openCompPicker(${idx})">Change</button>
          <button class="btn-mini red" onclick="clearCompSlot(${idx})">Clear</button>
        </div>
      </div>
    `;
  }).join("");

  const sceneSlot = compSlots.find((s) => s && s.category === "scenes");
  $("comp-ratio-badge").textContent = sceneSlot?.aspect_ratio
    ? `Ratio: ${sceneSlot.aspect_ratio} (from Scene)`
    : `Ratio: ${state.ratio}`;
  const built = buildStrictRolePrompt(compSlots, compFidelity, $("comp-extra")?.value || "", compBlueprintMode);
  $("comp-prompt").value = built;
}

window.clearCompSlot = (idx) => {
  compSlots[idx] = null;
  renderComposeSlots();
};

window.openCompPicker = async (slotIdx) => {
  compActiveSlot = slotIdx;
  $("comp-picker-title").textContent = `Pick Asset for Image ${slotIdx + 1}`;
  $("comp-picker-search").value = "";
  $("comp-picker-modal").classList.remove("hidden");
  if (!compAllAssets.length) {
    const data = await api("/api/library?cat=all");
    compAllAssets = data.items || [];
  }
  renderCompPickerGrid();
};

function renderCompPickerGrid() {
  const q = ($("comp-picker-search").value || "").trim().toLowerCase();
  const icons = { characters: "👤", scenes: "🎬", clothing: "👕", items: "🎒", environments: "🏞" };
  const list = compAllAssets.filter((it) => {
    if (compPickerCat !== "all" && it.category !== compPickerCat) return false;
    if (q && !(it.name + " " + (it.description || "")).toLowerCase().includes(q)) return false;
    return true;
  });
  const grid = $("comp-picker-grid");
  if (!list.length) {
    grid.innerHTML = `<div class="muted">No matching assets in Library.</div>`;
    return;
  }
  grid.innerHTML = list.map((it) => {
    const thumb = it.refs?.[0] ? `/api/library_img/${it.category}/${encodeURIComponent(it.id)}/${encodeURIComponent(it.refs[0])}` : "";
    return `
      <div class="gal-card" style="cursor:pointer;" onclick='assignCompSlot(${arg(it.category)}, ${arg(it.id)})'>
        ${thumb ? `<img src="${thumb}" alt="${esc(it.name)}" />` : ""}
        <div class="gal-meta">
          <div style="font-size:12px;font-weight:700;">${icons[it.category] || "◆"} ${esc(it.name)}</div>
          <span class="ref-role-badge role-${it.category}" style="position:static;align-self:flex-start;">${ROLE_LABELS[it.category] || it.category}</span>
        </div>
      </div>
    `;
  }).join("");
}

window.setCompSlotRef = (idx, refFn) => {
  if (!compSlots[idx]) return;
  compSlots[idx]._selectedRef = refFn;
  renderComposeSlots();
};

window.toggleCompUseDesc = (idx, checked) => {
  if (!compSlots[idx]) return;
  compSlots[idx]._useDesc = Boolean(checked);
  $("comp-prompt").value = buildStrictRolePrompt(compSlots, compFidelity, $("comp-extra")?.value || "", compBlueprintMode);
};

window.assignCompSlot = (category, id) => {
  const it = compAllAssets.find((x) => x.category === category && x.id === id);
  if (!it) return;
  // Default ON only for Scenes; OFF for Characters/Clothing/Items/Environments so
  // old photo background/pose descriptions don't overpower the Scene.
  compSlots[compActiveSlot] = { ...it, _useDesc: category === "scenes" && Boolean((it.description || "").trim()) };
  $("comp-picker-modal").classList.add("hidden");
  renderComposeSlots();
};

$("btn-comp-picker-close").onclick = () => $("comp-picker-modal").classList.add("hidden");
$("comp-picker-search").addEventListener("input", renderCompPickerGrid);
$("comp-picker-cats").addEventListener("click", (e) => {
  const btn = e.target.closest(".chip");
  if (!btn) return;
  $("comp-picker-cats").querySelectorAll(".chip").forEach((c) => c.classList.remove("active"));
  btn.classList.add("active");
  compPickerCat = btn.dataset.cat;
  renderCompPickerGrid();
});
$("comp-fidelity-group").addEventListener("click", (e) => {
  const btn = e.target.closest(".chip");
  if (!btn) return;
  $("comp-fidelity-group").querySelectorAll(".chip").forEach((c) => c.classList.remove("active"));
  btn.classList.add("active");
  compFidelity = btn.dataset.fid || "balanced";
  renderComposeSlots();
});
$("comp-extra").addEventListener("input", () => {
  $("comp-prompt").value = buildStrictRolePrompt(compSlots, compFidelity, $("comp-extra").value, compBlueprintMode);
});
$("comp-blueprint-mode")?.addEventListener("change", (e) => {
  compBlueprintMode = Boolean(e.target.checked);
  renderComposeSlots();
});
$("btn-comp-clear").onclick = () => {
  for (let i = 0; i < 4; i++) compSlots[i] = null;
  $("comp-extra").value = "";
  renderComposeSlots();
};

async function stageComposeToStudio(autoGenerate) {
  const filled = compSlots.filter(Boolean);
  if (!filled.length) { toast("Pick at least one Library asset first.", "err"); return; }
  const sceneSlot = filled.find((it) => it.category === "scenes");
  if (compBlueprintMode && sceneSlot && !(sceneSlot.description || "").trim()) {
    toast("Tip: this Scene has no blueprint yet — open Library → Edit → Describe for best results.", "info");
  }
  const chosen = compBlueprintMode && sceneSlot
    ? filled.filter((it) => it.category !== "scenes")
    : orderRefsForQwen(compSlots);
  const promptText = ($("comp-prompt").value || "").trim() || buildStrictRolePrompt(filled, compFidelity, $("comp-extra").value, compBlueprintMode);
  state.refs = [];
  if (sceneSlot && sceneSlot.aspect_ratio && RATIO_MAP[sceneSlot.aspect_ratio]) {
    state.ratio = sceneSlot.aspect_ratio;
    $("ratio-group").querySelectorAll(".chip").forEach((c) => c.classList.toggle("active", c.textContent.trim() === sceneSlot.aspect_ratio));
    const [w, h] = calcDims(state.ratio, state.resTier);
    applyResolution(w, h);
  }
  for (const it of chosen) {
    const usePayload = { category: it.category, id: it.id };
    if (it._selectedRef) usePayload.ref = it._selectedRef;
    const res = await api("/api/library/use", { method: "POST", body: JSON.stringify(usePayload) });
    if (res.ok && res.refs?.[0]) {
      state.refs.push({ ...res.refs[0], label: res.name, role: res.category, description: res.description || "" });
    }
  }
  state.sceneFidelity = compFidelity;
  $("scene-fidelity-group")?.querySelectorAll(".chip").forEach((c) => c.classList.toggle("active", c.dataset.fid === compFidelity));
  $("denoise-input").value = 1.0;
  $("denoise-val").textContent = "1.00";
  renderRefs();
  $("prompt-input").value = promptText;
  document.querySelector('.rail-btn[data-view="studio"]').click();
  if (autoGenerate) {
    $("draft-grid-wrap").classList.add("hidden");
    setStatus("Generating composed image...");
    submitGeneration({ denoise: 1.0 });
  } else {
    setStatus(`Loaded ${state.refs.length} asset(s) from Compose`);
  }
}

$("btn-comp-load").onclick = () => stageComposeToStudio(false);
$("btn-comp-generate").onclick = () => stageComposeToStudio(true);

// --- Asset Library (Characters / Clothing / Items / Environments) ---
let libCat = "all";
let libTagFilter = "";
let libSelected = new Set(); // Set of "category::id"
let libPendingSource = null; // {source: "output"|"refs"|"upload"|"edit", ...}
let libItemsCache = [];

function updateLibBatchBar() {
  const bar = $("lib-batch-bar");
  if (!bar) return;
  $("lib-sel-count").textContent = `${libSelected.size} selected`;
  bar.classList.toggle("hidden", libSelected.size === 0);
}

let sheetPollTimer = null;
let openSheetAsset = null; // { category, id }
const SHEET_ANGLES = [
  ["front_closeup", "Front Close-Up"],
  ["three_quarter_left", "3/4 Left"],
  ["three_quarter_right", "3/4 Right"],
  ["side_profile", "Side Profile"],
  ["full_body", "Full Body"],
];

function ensureSheetPolling(items) {
  const anyActive = (items || []).some((it) => (it.sheet_job && it.sheet_job.active) || it.desc_state === "queued" || it.desc_state === "running");
  if (anyActive && !sheetPollTimer) {
    sheetPollTimer = setInterval(() => {
      loadLibrary();
    }, 2000);
  } else if (!anyActive && sheetPollTimer) {
    clearInterval(sheetPollTimer);
    sheetPollTimer = null;
  }
}

async function loadLibrary() {
  const q = encodeURIComponent($("lib-search")?.value?.trim() || "");
  const tg = encodeURIComponent(libTagFilter || "");
  const data = await api(`/api/library?cat=${encodeURIComponent(libCat)}&q=${q}&tag=${tg}`);
  libItemsCache = data.items || [];
  ensureSheetPolling(libItemsCache);
  const counts = data.counts || {};
  const tabLabels = { all: "All", characters: "👤 Characters", scenes: "🎬 Scenes", clothing: "👕 Clothing", items: "🎒 Items", environments: "🏞 Environments" };
  $("lib-cat-group")?.querySelectorAll(".chip").forEach((btn) => {
    const c = btn.dataset.cat;
    if (tabLabels[c] && counts[c] !== undefined) btn.textContent = `${tabLabels[c]} (${counts[c]})`;
  });
  const tagsBar = $("lib-tags-bar");
  const allTags = data.all_tags || [];
  if (tagsBar) {
    if (allTags.length) {
      tagsBar.classList.remove("hidden");
      tagsBar.innerHTML = `<button class="chip ${!libTagFilter ? "active" : ""}" onclick="setLibTag('')">All Tags</button>` +
        allTags.map((t) => `<button class="chip ${libTagFilter === t ? "active" : ""}" onclick="setLibTag(${arg(t)})">#${esc(t)}</button>`).join("");
    } else {
      tagsBar.classList.add("hidden");
    }
  }
  const grid = $("library-grid");
  const icons = { characters: "👤", scenes: "🎬", clothing: "👕", items: "🎒", environments: "🏞" };
  if (!libItemsCache.length) {
    grid.innerHTML = `<div class="muted">No saved assets in this category yet. Generate an image and click <strong>＋ Library</strong>, or click <strong>＋ Upload Image</strong>.</div>`;
    return;
  }
  const validKeys = new Set(libItemsCache.map((it) => `${it.category}::${it.id}`));
  for (const k of [...libSelected]) {
    if (!validKeys.has(k)) libSelected.delete(k);
  }
  updateLibBatchBar();
  grid.innerHTML = libItemsCache.map((it) => {
    const selKey = `${it.category}::${it.id}`;
    const isSel = libSelected.has(selKey);
    const thumb = it.refs?.[0] ? `/api/library_img/${it.category}/${encodeURIComponent(it.id)}/${encodeURIComponent(it.refs[0])}` : "";
    const job = it.sheet_job;
    const isGeneratingSheet = Boolean(job && job.active);
    const hasSheet = it.sheet && Object.keys(it.sheet).length > 0;
    const descProgHtml = it.desc_state === "running"
      ? `<div class="sheet-prog-wrap"><div class="sheet-prog-text">⏳ Describing...</div></div>`
      : (it.desc_state === "queued"
        ? `<div class="sheet-prog-wrap"><div class="sheet-prog-text" style="color:#fde68a;">🕒 Description queued</div></div>`
        : "");
    const sheetProgHtml = isGeneratingSheet
      ? `<div class="sheet-prog-wrap">
           <div class="prog-track"><div class="prog-fill" style="width:${Math.round(((job.done || 0) / Math.max(1, job.total || 5)) * 100)}%"></div></div>
           <div class="sheet-prog-text">Sheet ${job.done || 0}/${job.total || 5} • ${esc(job.current || "working...")}</div>
         </div>`
      : "";
    const cleanBtn = (it.category === "characters" || it.category === "clothing" || it.category === "items")
      ? `<button class="btn-mini" onclick='cleanCharacter(${arg(it.category)}, ${arg(it.id)})' title="Generate a clean neutral-background cutout (keeps original backup)">Clean</button>`
      : "";
    const charBtns = it.category === "characters"
      ? `<button class="btn-mini" ${isGeneratingSheet ? "disabled" : ""} onclick='runSheet5(${arg(it.category)}, ${arg(it.id)})' title="Generate 5 consistent angles in the background">${isGeneratingSheet ? "⏳ Sheet..." : "5× Sheet"}</button>
         ${hasSheet ? `<button class="btn-mini purple" onclick='openSheetModal(${arg(it.category)}, ${arg(it.id)})' title="Preview variations, pick default, or remake any angle">View Sheet</button>` : ""}`
      : "";
    const tagsHtml = (it.tags || []).length
      ? `<div class="lib-tags-row">${it.tags.map((t) => `<span class="lib-tag">#${esc(t)}</span>`).join("")}</div>`
      : "";
    const multiRefs = (it.refs || []).length > 1
      ? `<div class="char-ref-strip" title="Click a thumbnail to set it as the primary reference">` +
        it.refs.map((rf, idx) => {
          const rurl = `/api/library_img/${it.category}/${encodeURIComponent(it.id)}/${encodeURIComponent(rf)}`;
          return `<img class="char-ref-thumb ${idx === 0 ? "primary" : ""}" src="${rurl}" title="${idx === 0 ? "Primary reference" : "Click to set as primary"}" onclick='setLibPrimary(${arg(it.category)}, ${arg(it.id)}, ${arg(rf)})' />`;
        }).join("") +
        `</div>`
      : "";
    return `
      <div class="gal-card ${isSel ? "selected" : ""}" data-sel="${esc(selKey)}">
        <input type="checkbox" class="gal-check lib-check" data-sel="${esc(selKey)}" ${isSel ? "checked" : ""} title="Select asset" />
        ${thumb ? `<img src="${thumb}" alt="${esc(it.name)}" />` : ""}
        ${descProgHtml}
        ${sheetProgHtml}
        <div class="gal-meta">
          <div style="font-size:12px;font-weight:700;">${icons[it.category] || "◆"} ${esc(it.name)}</div>
          <div class="gal-name" title="${esc(it.description)}">${esc(it.description || "(no description)")}</div>
          ${tagsHtml}
          ${multiRefs}
          <div class="insp-btn-row" style="flex-wrap:wrap;">
            <button class="btn-mini purple" onclick='useLibAsset(${arg(it.category)}, ${arg(it.id)})'>＋ Use</button>
            <button class="btn-mini" onclick='editLibAsset(${arg(it.category)}, ${arg(it.id)})'>Edit</button>
            ${cleanBtn}
            ${charBtns}
            <button class="btn-mini red" onclick='delLibAsset(${arg(it.category)}, ${arg(it.id)})'>Del</button>
          </div>
        </div>
      </div>
    `;
  }).join("");
  grid.querySelectorAll(".lib-check").forEach((chk) => {
    chk.addEventListener("click", (e) => e.stopPropagation());
    chk.addEventListener("change", () => {
      const key = chk.dataset.sel;
      if (chk.checked) libSelected.add(key);
      else libSelected.delete(key);
      chk.closest(".gal-card")?.classList.toggle("selected", chk.checked);
      updateLibBatchBar();
    });
  });
  if (openSheetAsset) {
    const cur = libItemsCache.find((x) => x.category === openSheetAsset.category && x.id === openSheetAsset.id);
    if (cur) renderSheetModal(cur);
  }
}

window.setLibTag = (t) => {
  libTagFilter = t || "";
  loadLibrary();
};

window.setLibPrimary = async (category, id, ref) => {
  const res = await api("/api/library/set_primary", { method: "POST", body: JSON.stringify({ category, id, ref }) });
  if (res.ok) {
    compAllAssets = [];
    setStatus("Updated primary reference image");
    loadLibrary();
    if (libPendingSource && libPendingSource.source === "edit" && libPendingSource.id === id) {
      renderEditRefs(res.item);
    }
  }
};

window.cleanCharacter = async (category, id) => {
  const res = await api("/api/library/clean_character", { method: "POST", body: JSON.stringify({ category, id }) });
  if (!res.ok) { alert(res.error || "Could not clean portrait"); return; }
  setStatus(res.message || "Cleaning portrait...");
  // Refresh Library automatically once generation finishes
  const waitTimer = setInterval(async () => {
    try {
      const s = await api("/api/status");
      if (!s.gen?.active) {
        clearInterval(waitTimer);
        compAllAssets = [];
        loadLibrary();
        setStatus(s.gen?.text || "Portrait cleaned!");
      }
    } catch { clearInterval(waitTimer); }
  }, 1800);
};

function renderEditRefs(it) {
  const wrap = $("lib-edit-refs-wrap");
  const list = $("lib-edit-refs");
  if (!it || !(it.refs || []).length) { wrap.classList.add("hidden"); return; }
  wrap.classList.remove("hidden");
  list.innerHTML = it.refs.map((rf, idx) => {
    const rurl = `/api/library_img/${it.category}/${encodeURIComponent(it.id)}/${encodeURIComponent(rf)}`;
    return `<div class="edit-ref-item ${idx === 0 ? "primary" : ""}" onclick='setLibPrimary(${arg(it.category)}, ${arg(it.id)}, ${arg(rf)})' title="${idx === 0 ? "Primary image" : "Click to set as primary"}"><img src="${rurl}" />${idx === 0 ? `<span class="edit-ref-badge">PRIMARY</span>` : ""}</div>`;
  }).join("");
}

window.useLibAsset = async (category, id) => {
  const res = await api("/api/library/use", { method: "POST", body: JSON.stringify({ category, id }) });
  if (!res.ok) { alert(res.error || "Could not load asset"); return; }
  for (const r of (res.refs || [])) {
    if (state.refs.length < 4) {
      state.refs.push({ ...r, label: res.name, role: res.category, description: res.description || "" });
    }
  }
  if (res.category === "scenes" && res.aspect_ratio && RATIO_MAP[res.aspect_ratio]) {
    state.ratio = res.aspect_ratio;
    $("ratio-group").querySelectorAll(".chip").forEach((c) => c.classList.toggle("active", c.textContent.trim() === res.aspect_ratio));
    const [w, h] = calcDims(state.ratio, state.resTier);
    applyResolution(w, h);
    if (res.fidelity) {
      state.sceneFidelity = res.fidelity;
      $("scene-fidelity-group")?.querySelectorAll(".chip").forEach((c) => c.classList.toggle("active", c.dataset.fid === res.fidelity));
    }
  }
  renderRefs();
  const combined = buildSceneCombinePrompt();
  if (combined) {
    $("prompt-input").value = combined;
  } else if (res.description) {
    const box = $("prompt-input");
    const cur = box.value.trim();
    if (!cur.toLowerCase().includes(res.description.toLowerCase())) {
      box.value = cur ? `${res.description}, ${cur}` : res.description;
    }
  }
  document.querySelector('.rail-btn[data-view="studio"]').click();
  setStatus(res.category === "scenes" ? `Scene '${res.name}' loaded (${state.ratio})` : `Added ${res.name} (${res.category}) to scene`);
};

function updateLibCleanVisibility() {
  const isNewChar = libPendingSource && libPendingSource.source !== "edit" && $("lib-cat").value === "characters";
  $("lib-clean-wrap")?.classList.toggle("hidden", !isNewChar);
}
function updateLibCleanHint() {
  const isChar = $("lib-cat").value === "characters";
  const txt = ($("lib-desc").value || "").toLowerCase();
  const messy = /\b(phone|smartphone|mirror|selfie|holding|cup|mug|glass|drink)\b/.test(txt);
  $("lib-clean-hint")?.classList.toggle("hidden", !(isChar && messy));
}
$("lib-desc")?.addEventListener("input", updateLibCleanHint);
$("lib-name")?.addEventListener("input", () => { $("lib-name").dataset.userEdited = "1"; });
$("lib-cat")?.addEventListener("change", () => {
  updateLibCleanVisibility();
  updateLibCleanHint();
  if (libPendingSource && libPendingSource.source !== "edit" && !$("lib-name").dataset.userEdited) {
    getNextAssetName($("lib-cat").value).then((nm) => { if (!$("lib-name").dataset.userEdited) $("lib-name").value = nm; });
  }
});

window.editLibAsset = (category, id) => {
  const it = libItemsCache.find((x) => x.category === category && x.id === id);
  if (!it) return;
  libPendingSource = { source: "edit", old_category: category, id };
  $("lib-modal-sub").textContent = `Editing: ${it.name}`;
  $("lib-name").value = it.name || "";
  $("lib-cat").value = category;
  $("lib-desc").value = it.description || "";
  $("lib-tags").value = (it.tags || []).join(", ");
  $("lib-clean-on-save").checked = false;
  updateLibCleanVisibility();
  updateLibCleanHint();
  renderEditRefs(it);
  $("btn-lib-confirm").textContent = "Save Changes";
  $("lib-modal").classList.remove("hidden");
};

window.runSheet5 = async (category, id, angles = null) => {
  const payload = { category, id };
  if (Array.isArray(angles) && angles.length) payload.angles = angles;
  const res = await api("/api/library/sheet5", { method: "POST", body: JSON.stringify(payload) });
  if (!res.ok) { toast(res.error || "Could not start variation generation", "err"); return; }
  toast(res.message || "Generating variations in background...", "ok");
  setStatus(res.message || "Generating variations in background...");
  loadLibrary();
};

let lastSheetSig = "";
window.openSheetModal = (category, id) => {
  const it = libItemsCache.find((x) => x.category === category && x.id === id);
  if (!it) return;
  openSheetAsset = { category, id };
  lastSheetSig = "";
  renderSheetModal(it, true);
  $("sheet-modal").classList.remove("hidden");
};

function renderSheetModal(it, force = false) {
  $("sheet-modal-title").textContent = `${it.name} — 5-Angle Variations`;
  const primaryRef = it.refs?.[0] || "";
  const sheetMap = it.sheet || {};
  const job = it.sheet_job;
  const busy = Boolean(job && job.active);
  const done = Number(job?.done || 0);
  const total = Math.max(1, Number(job?.total || 5));
  const curKey = job?.current_key || "";
  const queuedKeys = Array.isArray(job?.queue) ? job.queue.map((q) => (Array.isArray(q) ? q[0] : q)) : [];
  const bust = Number(job?.updated || 0);

  const progWrap = $("sheet-modal-prog-wrap");
  if (busy) {
    progWrap.classList.remove("hidden");
    $("sheet-modal-prog-fill").style.width = `${Math.round((done / total) * 100)}%`;
    $("sheet-modal-prog-text").textContent = `Generating ${done}/${total} — ${job.current || "working..."}${queuedKeys.length ? ` (+${queuedKeys.length} queued)` : ""}`;
    $("sheet-modal-status").textContent = `${done}/${total} complete`;
  } else {
    progWrap.classList.add("hidden");
    $("sheet-modal-status").textContent = job?.error ? `Error: ${job.error}` : "Ready";
  }
  $("btn-sheet-remake-all").disabled = busy;

  // Skip rebuilding DOM/images if nothing actually changed — prevents flashing!
  const sig = JSON.stringify([it.id, primaryRef, sheetMap, busy, done, total, curKey, queuedKeys, bust]);
  if (!force && sig === lastSheetSig) return;
  lastSheetSig = sig;

  const lbList = SHEET_ANGLES.filter(([k]) => sheetMap[k]).map(([k, lbl]) => ({
    label: `${it.name} — ${lbl}`,
    url: `/api/library_img/${it.category}/${encodeURIComponent(it.id)}/${encodeURIComponent(sheetMap[k])}?v=${bust}`,
  }));
  window._sheetLbItems = lbList;
  $("sheet-modal-grid").innerHTML = SHEET_ANGLES.map(([key, label]) => {
    const fn = sheetMap[key];
    const isDefault = Boolean(fn && fn === primaryRef);
    const isCurrent = busy && curKey === key;
    const isQueued = busy && queuedKeys.includes(key);
    const imgUrl = fn ? `/api/library_img/${it.category}/${encodeURIComponent(it.id)}/${encodeURIComponent(fn)}?v=${bust}` : "";
    const lbIdx = lbList.findIndex((x) => x.label.endsWith(`— ${label}`));
    const stateBadge = isCurrent
      ? `<div class="muted small" style="text-align:center;color:#c4b5fd;">⏳ Generating...</div>`
      : (isQueued ? `<div class="muted small" style="text-align:center;color:#fde68a;">🕒 Queued</div>` : "");
    return `
      <div class="sheet-card ${isDefault ? "default" : ""}">
        ${fn ? `<img src="${imgUrl}" alt="${esc(label)}" style="cursor:zoom-in;${isCurrent ? "opacity:0.45;" : ""}" onclick="openLightbox(window._sheetLbItems, ${lbIdx})" title="Click to zoom full size" />` : `<div class="sheet-empty">${isCurrent ? "⏳ Generating..." : (isQueued ? "🕒 Queued" : "Not generated yet")}</div>`}
        <div class="sheet-card-meta">
          <div class="sheet-angle-name">${esc(label)}</div>
          ${stateBadge}
          <div class="insp-btn-row" style="justify-content:center;">
            ${fn ? `<button class="btn-mini ${isDefault ? "purple" : ""}" onclick='setLibPrimary(${arg(it.category)}, ${arg(it.id)}, ${arg(fn)})'>${isDefault ? "★ Default" : "☆ Default"}</button>` : ""}
            <button class="btn-mini" ${isCurrent || isQueued ? "disabled" : ""} onclick='runSheet5(${arg(it.category)}, ${arg(it.id)}, [${arg(key)}])' title="${busy ? "Queue remake for this angle" : "Remake just this angle"}">↻</button>
          </div>
        </div>
      </div>
    `;
  }).join("");
}

function closeSheetModal() {
  openSheetAsset = null;
  $("sheet-modal").classList.add("hidden");
}
$("btn-sheet-close").onclick = closeSheetModal;
$("btn-sheet-done").onclick = closeSheetModal;
$("btn-sheet-remake-all").onclick = () => {
  if (!openSheetAsset) return;
  runSheet5(openSheetAsset.category, openSheetAsset.id);
};

let pendingDelLib = null;
window.delLibAsset = async (category, id) => {
  if (!state.confirmDeleteLibrary) {
    await api("/api/library/delete", { method: "POST", body: JSON.stringify({ category, id }) });
    loadLibrary();
    return;
  }
  const it = libItemsCache.find((x) => x.category === category && x.id === id);
  pendingDelLib = { category, id };
  $("del-lib-sub").textContent = `Permanently delete '${it ? it.name : id}' from your Library?`;
  $("del-lib-dont-ask").checked = false;
  $("del-lib-modal").classList.remove("hidden");
};
function closeDelLibModal() {
  pendingDelLib = null;
  $("del-lib-modal").classList.add("hidden");
}
$("btn-del-lib-close").onclick = closeDelLibModal;
$("btn-del-lib-cancel").onclick = closeDelLibModal;
$("btn-del-lib-confirm").onclick = async () => {
  if (!pendingDelLib) return;
  const target = pendingDelLib;
  if ($("del-lib-dont-ask").checked) {
    state.confirmDeleteLibrary = false;
    $("set-confirm-del-lib").checked = false;
    api("/api/config", { method: "POST", body: JSON.stringify({ config: { confirm_delete_library: false } }) }).catch(() => {});
  }
  closeDelLibModal();
  await api("/api/library/delete", { method: "POST", body: JSON.stringify(target) });
  loadLibrary();
};

$("btn-lib-sel-all")?.addEventListener("click", () => {
  libItemsCache.forEach((it) => libSelected.add(`${it.category}::${it.id}`));
  $("library-grid").querySelectorAll(".gal-card").forEach((c) => c.classList.add("selected"));
  $("library-grid").querySelectorAll(".lib-check").forEach((chk) => { chk.checked = true; });
  updateLibBatchBar();
});
$("btn-lib-sel-clear")?.addEventListener("click", () => {
  libSelected.clear();
  $("library-grid").querySelectorAll(".gal-card").forEach((c) => c.classList.remove("selected"));
  $("library-grid").querySelectorAll(".lib-check").forEach((chk) => { chk.checked = false; });
  updateLibBatchBar();
});
$("btn-lib-del-sel")?.addEventListener("click", async () => {
  const items = [...libSelected].map((k) => {
    const [category, id] = k.split("::");
    return { category, id };
  });
  if (!items.length) return;
  if (state.confirmDeleteLibrary && !(await askConfirm("Delete Selected Assets?", `Permanently delete ${items.length} selected asset(s) from Library?`, "Delete All"))) return;
  const res = await api("/api/library/batch_delete", { method: "POST", body: JSON.stringify({ items }) });
  libSelected.clear();
  compAllAssets = [];
  updateLibBatchBar();
  if (res.ok) toast(`Deleted ${res.removed} asset(s)`, "ok");
  loadLibrary();
});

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
  delete $("lib-name").dataset.userEdited;
  $("lib-desc").value = "";
  $("lib-tags").value = "";
  $("lib-clean-on-save").checked = false;
  $("lib-edit-refs-wrap").classList.add("hidden");
  updateLibCleanVisibility();
  updateLibCleanHint();
  $("btn-lib-confirm").textContent = "Save Asset";
  $("lib-modal").classList.remove("hidden");
  if (!sourceObj || sourceObj.source !== "edit") {
    getNextAssetName($("lib-cat").value).then((nm) => {
      if (!$("lib-name").dataset.userEdited) $("lib-name").value = nm;
    });
  }
}
$("btn-save-asset").onclick = () => {
  if (!state.lastFile) { alert("Generate an image first."); return; }
  openLibModal({ source: "output", output_file: state.lastFile }, `Saving: ${state.lastFile}`);
};
$("btn-lib-save-refs").onclick = () => {
  if (!state.refs.length) { alert("Add reference image(s) in Create first."); return; }
  openLibModal({ source: "refs", ref_files: state.refs.map((r) => r.filename) }, `Saving ${state.refs.length} current reference image(s)`);
};
$("btn-lib-export").onclick = () => {
  $("lib-export-cat").value = libCat || "all";
  $("lib-export-modal").classList.remove("hidden");
};
$("btn-lib-exp-close").onclick = () => $("lib-export-modal").classList.add("hidden");
$("btn-lib-exp-cancel").onclick = () => $("lib-export-modal").classList.add("hidden");
$("btn-lib-exp-go").onclick = () => {
  const cat = $("lib-export-cat").value || "all";
  $("lib-export-modal").classList.add("hidden");
  window.location.href = `/api/library/export?cat=${encodeURIComponent(cat)}`;
  setStatus(`Exporting library (${cat})...`);
};
$("btn-lib-import").onclick = () => $("lib-import-input").click();
$("lib-import-input").onchange = (e) => {
  const file = e.target.files?.[0];
  e.target.value = "";
  if (!file) return;
  const reader = new FileReader();
  reader.onload = async () => {
    setStatus(`Importing ${file.name}...`);
    const res = await api("/api/library/import", {
      method: "POST",
      body: JSON.stringify({ data_url: reader.result }),
    });
    if (res.ok) {
      compAllAssets = [];
      loadLibrary();
      toast(`Imported ${res.imported} asset(s) into Library`, "ok");
    } else {
      toast(res.error || "Import failed", "err");
    }
  };
  reader.readAsDataURL(file);
};
$("btn-lib-upload").onclick = () => $("lib-file-input").click();
$("lib-file-input").onchange = (e) => {
  const files = [...(e.target.files || [])];
  e.target.value = "";
  if (!files.length) return;
  if (files.length > 1) {
    bulkAddToLibrary(files);
    return;
  }
  const file = files[0];
  const reader = new FileReader();
  reader.onload = () => openLibModal({ source: "upload", filename: file.name, data_url: reader.result }, `Uploading: ${file.name}`);
  reader.readAsDataURL(file);
};
$("btn-lib-describe").onclick = async () => {
  if (!libPendingSource) return;
  const btn = $("btn-lib-describe");
  btn.disabled = true; btn.textContent = "⏳...";
  const cat = $("lib-cat").value;
  const res = await api("/api/library/describe", {
    method: "POST",
    body: JSON.stringify({ ...libPendingSource, category: cat }),
  });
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
  const isEdit = libPendingSource.source === "edit";
  const cat = $("lib-cat").value;
  const descText = $("lib-desc").value.trim();
  const cleanAfter = !isEdit && cat === "characters" && $("lib-clean-on-save").checked;
  const endpoint = isEdit ? "/api/library/update" : "/api/library/save";
  const res = await api(endpoint, {
    method: "POST",
    body: JSON.stringify({
      ...libPendingSource,
      name,
      category: cat,
      description: descText,
      tags: $("lib-tags").value.trim(),
    }),
  });
  if (!res.ok) { toast(res.error || "Save failed", "err"); return; }
  $("lib-modal").classList.add("hidden");
  compAllAssets = [];
  toast(`Saved '${name}' (${cat})`, "ok");
  // Queue Scene Blueprint safely in the background (waits if ComfyUI is generating!).
  if (!isEdit && cat === "scenes" && !descText && res.item?.id) {
    const qRes = await api("/api/library/enqueue_describe", {
      method: "POST",
      body: JSON.stringify({ category: "scenes", id: res.item.id, mode: "scene_blueprint" }),
    });
    if (qRes.waiting_for_gen) {
      toast("Description queued (waiting for ComfyUI to finish first)", "info");
    }
  }
  loadLibrary();
  if (cleanAfter && res.item?.id) {
    cleanCharacter("characters", res.item.id);
  }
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
  if (!res.ok) toast(res.message, "err");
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
        <div class="setup-row-title">${esc(r.name)} ${r.installed ? `<span class="badge-ok">✓ Already in Lumira</span>` : `<span class="muted small">${(r.size_bytes / 1024 ** 3).toFixed(2)} GB${!r.can_use_in_place && r.in_place_reason ? ` • ${esc(r.in_place_reason)}` : ""}</span>`}</div>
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
$("btn-scan-continue").onclick = () => { api("/api/scan/stop", { method: "POST", body: "{}" }); $("scan-modal").classList.add("hidden"); openSetupModal(); };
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
