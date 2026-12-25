import base64
import json
import os
import random
import re
import shutil
import subprocess
import sys
import threading
import time
import tkinter as tk
import uuid
import webbrowser
from io import BytesIO
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk
from urllib.request import Request, urlopen

APP_DIR = Path(__file__).resolve().parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from hardware import check_environment, get_gpu_usage, get_ram_usage
from model_manager import ModelManagerWindow, format_gb
from ui_helpers import (
    CompareWindow,
    GalleryGridWindow,
    MiniWebSocketClient,
    ZoomImageWindow,
    add_tooltip,
    apply_dark_titlebar,
    check_model_compatibility,
    folder_size_bytes,
    install_crash_logger,
)

try:
    from tkinterdnd2 import DND_FILES, TkinterDnD
    HAS_DND = True
except Exception:
    DND_FILES = None
    TkinterDnD = None
    HAS_DND = False

try:
    from PIL import Image, ImageTk
    HAS_PIL = True
except Exception:
    HAS_PIL = False

# ---------------------------------------------------------------------------
# 100% Portable Relative Paths & Zero-Trace Caches (#8)
# ---------------------------------------------------------------------------
ROOT_DIR = APP_DIR.parent
ENGINE_DIR = ROOT_DIR / "engine"
COMFY_DIR = ENGINE_DIR / "ComfyUI"
COMFY_PY = COMFY_DIR / ".venv" / "Scripts" / "python.exe"
COMFY_USER_DIR = ENGINE_DIR / "user"
MODELS_DIR = ROOT_DIR / "models"
CAPTION_CACHE = MODELS_DIR / "captioners"
CACHE_DIR = ROOT_DIR / "cache"
INPUT_DIR = ROOT_DIR / "input"
DEFAULT_OUTPUT_DIR = ROOT_DIR / "output"
LOGS_DIR = ROOT_DIR / "logs"
BACKEND_LOG = LOGS_DIR / "backend.log"
BACKEND_PID_FILE = LOGS_DIR / "backend.pid"
CRASH_LOG = LOGS_DIR / "studio_crash.log"
EXTRA_PATHS_FILE = ENGINE_DIR / "extra_model_paths.yaml"
CATALOG_FILE = APP_DIR / "models_catalog.json"
CONFIG_FILE = APP_DIR / "config.json"
PRESETS_FILE = APP_DIR / "presets.json"
HISTORY_FILE = APP_DIR / "history.json"
CAPTION_HELPER = APP_DIR / "caption_helper.py"
ICON_FILE = APP_DIR / "studio.ico"

DEFAULT_UNET = "qwen-image-2.1-omni-v0.2-BF16.safetensors"
DEFAULT_CLIP = "qwen3vl_8b_w4a8.safetensors"
DEFAULT_VAE = "qwen_image_2.1_vae_bf16.safetensors"
DEFAULT_LORA_8 = "chatrlabs-omni-turbo-v0.2-8step-fp32.safetensors"
DEFAULT_LORA_4 = "chatrlabs-omni-turbo-v0.2-4step-fp32.safetensors"

IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0

# Dark elevated palette (#1)
BG = "#0d1016"
PANEL = "#161a24"
PANEL_ALT = "#1f2533"
DROP_BG = "#182032"
DROP_GLOW = "#24365c"
BORDER = "#2b3345"
TEXT = "#eef2f9"
MUTED = "#929db4"
ACCENT = "#5b8cff"
ACCENT_HOVER = "#749eff"
ACCENT_PURPLE = "#8b5cf6"
GREEN = "#2ecc71"
GREEN_DARK = "#1c874a"
RED = "#ff5c6c"
RED_DARK = "#b33644"
AMBER = "#f5b041"


def ensure_dirs():
    for d in (
        MODELS_DIR / "diffusion_models",
        MODELS_DIR / "text_encoders",
        MODELS_DIR / "vae",
        MODELS_DIR / "loras",
        MODELS_DIR / "unet",
        MODELS_DIR / "checkpoints",
        MODELS_DIR / "clip",
        CAPTION_CACHE,
        CACHE_DIR / "hf",
        CACHE_DIR / "torch",
        CACHE_DIR / "xdg",
        COMFY_USER_DIR,
        INPUT_DIR,
        DEFAULT_OUTPUT_DIR,
        LOGS_DIR,
        ENGINE_DIR,
    ):
        d.mkdir(parents=True, exist_ok=True)


def write_extra_model_paths():
    # JSON-quoted path is safe for spaces and Unicode on Windows
    base = json.dumps(MODELS_DIR.as_posix())
    content = (
        "portable_models:\n"
        f"  base_path: {base}\n"
        "  diffusion_models: diffusion_models\n"
        "  text_encoders: text_encoders\n"
        "  vae: vae\n"
        "  loras: loras\n"
        "  unet: unet\n"
        "  checkpoints: checkpoints\n"
        "  clip: clip\n"
    )
    EXTRA_PATHS_FILE.write_text(content, encoding="utf-8")


def load_json(path: Path, default):
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            pass
    return default


def save_json(path: Path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def http_json(url: str, data: dict | None = None, timeout: float = 5.0):
    if data is not None:
        req = Request(url, data=json.dumps(data).encode("utf-8"), headers={"Content-Type": "application/json"}, method="POST")
    else:
        req = Request(url, headers={"Accept": "application/json"})
    with urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def http_bytes(url: str, timeout: float = 20.0):
    with urlopen(url, timeout=timeout) as resp:
        return resp.read()


def is_up(url: str) -> bool:
    try:
        http_json(url, timeout=1.5)
        return True
    except Exception:
        return False


def encode_image_data_url(image_path: str, max_side: int = 1024) -> str:
    if HAS_PIL:
        with Image.open(image_path) as im:
            im = im.convert("RGB")
            if max(im.size) > max_side:
                im.thumbnail((max_side, max_side), Image.LANCZOS)
            buf = BytesIO()
            im.save(buf, format="JPEG", quality=88)
            return f"data:image/jpeg;base64,{base64.b64encode(buf.getvalue()).decode('ascii')}"
    raw = Path(image_path).read_bytes()
    ext = Path(image_path).suffix.lower().lstrip(".")
    return f"data:image/{'jpeg' if ext in ('jpg', 'jpeg') else (ext or 'png')};base64,{base64.b64encode(raw).decode('ascii')}"


def list_local_files(category: str) -> list[str]:
    folder = MODELS_DIR / category
    if not folder.exists():
        return []
    return [p.name for p in sorted(folder.iterdir()) if p.is_file() and p.suffix.lower() in (".safetensors", ".gguf", ".ckpt", ".pt", ".pth")]


def slugify(text: str, max_len: int = 32) -> str:
    return re.sub(r"[^a-zA-Z0-9]+", "_", text).strip("_").lower()[:max_len] or "img"


def round32(val: int) -> int:
    return max(256, int(round(val / 32.0)) * 32)


def extract_comfy_metadata(png_path: Path) -> dict | None:
    if not HAS_PIL or png_path.suffix.lower() != ".png":
        return None
    try:
        with Image.open(png_path) as im:
            raw = im.info.get("prompt")
            if not raw:
                return None
            graph = json.loads(raw)
    except Exception:
        return None
    if not isinstance(graph, dict):
        return None
    meta = {}
    for node in graph.values():
        ct = node.get("class_type", "")
        inp = node.get("inputs") or {}
        if ct == "TextEncodeQwenImage21":
            meta["prompt"] = inp.get("prompt", "")
            meta["negative_prompt"] = inp.get("negative_prompt", "")
        elif ct == "KSampler":
            meta["seed"] = inp.get("seed")
            meta["steps"] = inp.get("steps")
            meta["cfg"] = inp.get("cfg")
            meta["denoise"] = inp.get("denoise")
        elif ct == "EmptyLatentImage":
            meta["width"] = inp.get("width")
            meta["height"] = inp.get("height")
    return meta if meta.get("prompt") else None


def resolve_output_dir(saved_value: str) -> Path:
    """Supports both relative-to-ROOT and absolute output paths (#9)."""
    if not saved_value:
        return DEFAULT_OUTPUT_DIR
    p = Path(saved_value)
    return p if p.is_absolute() else (ROOT_DIR / p).resolve()


def serialize_output_dir(out_dir: Path) -> str:
    try:
        rel = out_dir.resolve().relative_to(ROOT_DIR.resolve())
        return "" if str(rel) == "output" else rel.as_posix()
    except ValueError:
        return str(out_dir)


def kill_pid(pid: int):
    if pid <= 0:
        return
    try:
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=CREATE_NO_WINDOW)
    except Exception:
        pass


BaseTk = TkinterDnD.Tk if HAS_DND else tk.Tk


class QwenImageStudio(BaseTk):
    def __init__(self):
        install_crash_logger(CRASH_LOG)
        super().__init__()
        ensure_dirs()
        write_extra_model_paths()

        self.title("Qwen-Image 2.1 Studio (Portable)")
        self.geometry("1280x820")
        self.minsize(1060, 680)
        self.configure(bg=BG)
        apply_dark_titlebar(self)
        if ICON_FILE.exists():
            try:
                self.iconbitmap(str(ICON_FILE))
            except Exception:
                pass

        self.config_data = load_json(CONFIG_FILE, {})
        self.output_dir = resolve_output_dir(self.config_data.get("output_dir", ""))
        self.port = str(self.config_data.get("comfy_port", "8188"))
        self.vision_base = self.config_data.get("vision_api", "http://127.0.0.1:8080/v1").rstrip("/")
        self.extractor_mode = tk.StringVar(value=self.config_data.get("extractor_mode", "auto"))
        self.auto_clean_var = tk.BooleanVar(value=self.config_data.get("auto_clean_inputs", True))
        self.slug_naming_var = tk.BooleanVar(value=self.config_data.get("slug_naming", True))

        self.client_id = str(uuid.uuid4())
        self.backend_proc: subprocess.Popen | None = None
        self.stop_event = threading.Event()
        self.cancel_gen_event = threading.Event()
        self.generating = False
        self.describing = False
        self.adv_open = False
        self.log_open = False
        self.log_offset = 0
        self.ws_client: MiniWebSocketClient | None = None
        self.ws_step_info: tuple[int, int] | None = None
        self.step_start_ts = 0.0

        self.ref_images: list[str] = []
        self.ref_thumb_photos: list = []
        self.gallery_photos: list = []
        self.last_output_path: Path | None = None
        self.last_seed: int | None = None
        self.preview_photo = None

        self.presets: dict = load_json(PRESETS_FILE, {})
        self.history: list[dict] = load_json(HISTORY_FILE, [])

        # Form vars
        self.mode_var = tk.StringVar(value="turbo8")
        self.size_var = tk.StringVar(value="1024x1024")
        self.batch_var = tk.StringVar(value="1")
        self.steps_var = tk.StringVar(value="8")
        self.cfg_var = tk.StringVar(value="1.0")
        self.denoise_var = tk.DoubleVar(value=1.0)
        self.ref_res_var = tk.StringVar(value="1024")
        self.seed_var = tk.StringVar(value="-1")
        self.unet_var = tk.StringVar(value=self.config_data.get("unet", DEFAULT_UNET))
        self.clip_var = tk.StringVar(value=self.config_data.get("clip", DEFAULT_CLIP))
        self.vae_var = tk.StringVar(value=self.config_data.get("vae", DEFAULT_VAE))
        self.lora_var = tk.StringVar(value=self.config_data.get("lora", DEFAULT_LORA_8))
        self.preset_var = tk.StringVar(value="")

        # Status vars
        self.status_var = tk.StringVar(value="ComfyUI: OFFLINE")
        self.vram_var = tk.StringVar(value="VRAM: --")
        self.gpu_var = tk.StringVar(value="GPU: --")
        self.ram_var = tk.StringVar(value="RAM: --")
        self.gen_status_var = tk.StringVar(value="Ready.")
        self.vision_status_var = tk.StringVar(value="Vision: checking...")
        self.output_dir_var = tk.StringVar(value=str(self.output_dir))
        self.ref_count_var = tk.StringVar(value="0 / 4 reference images (drag & drop anywhere)")
        self.prog_text_var = tk.StringVar(value="")

        self._setup_styles()
        self._build_ui()
        self.refresh_model_dropdowns()
        self._refresh_preset_dropdown()
        self._restore_last_session()
        self._refresh_gallery()
        self._enable_drag_and_drop()
        self._run_first_run_check()
        self._start_monitor()
        self._start_ws()
        self._tail_log_loop()
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    @property
    def comfy_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def _save_config(self):
        self.config_data.update(
            {
                "output_dir": serialize_output_dir(self.output_dir),
                "comfy_port": self.port,
                "vision_api": self.vision_base,
                "extractor_mode": self.extractor_mode.get(),
                "auto_clean_inputs": self.auto_clean_var.get(),
                "slug_naming": self.slug_naming_var.get(),
                "unet": self.unet_var.get(),
                "clip": self.clip_var.get(),
                "vae": self.vae_var.get(),
                "lora": self.lora_var.get(),
            }
        )
        save_json(CONFIG_FILE, self.config_data)

    def _setup_styles(self):
        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure("TCombobox", fieldbackground=PANEL_ALT, background=PANEL_ALT, foreground=TEXT, arrowcolor=TEXT, bordercolor=BORDER)
        style.map("TCombobox", fieldbackground=[("readonly", PANEL_ALT)], foreground=[("readonly", TEXT)])
        style.configure("TRadiobutton", background=PANEL, foreground=TEXT)
        style.map("TRadiobutton", background=[("active", PANEL)], foreground=[("active", TEXT)])
        style.configure("TCheckbutton", background=PANEL, foreground=TEXT)
        style.configure("Horizontal.TProgressbar", troughcolor=PANEL_ALT, background=ACCENT, bordercolor=BORDER)
        style.configure("TNotebook", background=PANEL, borderwidth=0)
        style.configure("TNotebook.Tab", background=PANEL_ALT, foreground=MUTED, padding=[14, 6], font=("Segoe UI", 9, "bold"), borderwidth=0)
        style.map("TNotebook.Tab", background=[("selected", ACCENT), ("active", BORDER)], foreground=[("selected", "#ffffff"), ("active", TEXT)])

    def _btn(self, parent, text, bg, hover_bg, cmd, padx=9, pady=5, font_size=9, tip=None):
        b = tk.Button(
            parent,
            text=text,
            command=cmd,
            bg=bg,
            fg=TEXT,
            activebackground=hover_bg,
            activeforeground=TEXT,
            disabledforeground="#666d7c",
            relief="flat",
            font=("Segoe UI", font_size, "bold"),
            padx=padx,
            pady=pady,
            cursor="hand2",
        )
        b.bind("<Enter>", lambda e, btn=b, c=hover_bg: btn.configure(bg=c) if str(btn["state"]) == "normal" else None)
        b.bind("<Leave>", lambda e, btn=b, c=bg: btn.configure(bg=c) if str(btn["state"]) == "normal" else None)
        if tip:
            add_tooltip(b, tip)
        return b

    def _build_ui(self):
        # Top bar
        top = tk.Frame(self, bg=PANEL, highlightbackground=BORDER, highlightthickness=1, padx=14, pady=9)
        top.pack(fill="x", padx=12, pady=(10, 5))

        left = tk.Frame(top, bg=PANEL)
        left.pack(side="left")
        tk.Label(left, text="Qwen-Image 2.1 Studio", font=("Segoe UI", 15, "bold"), fg=TEXT, bg=PANEL).pack(side="left")
        tk.Label(left, text="  PORTABLE", font=("Segoe UI", 8, "bold"), fg=ACCENT, bg=PANEL_ALT, padx=6, pady=2).pack(side="left", padx=(8, 0))

        right = tk.Frame(top, bg=PANEL)
        right.pack(side="right")
        self.dot = tk.Canvas(right, width=12, height=12, bg=PANEL, highlightthickness=0)
        self.dot.pack(side="left", padx=(0, 6))
        self._dot_id = self.dot.create_oval(1, 1, 11, 11, fill=RED, outline="")
        tk.Label(right, textvariable=self.status_var, font=("Segoe UI", 9, "bold"), fg=TEXT, bg=PANEL).pack(side="left", padx=(0, 10))
        self._btn(right, "▶ Start", GREEN_DARK, GREEN, self._start_backend, tip="Start the bundled ComfyUI backend so you can generate images (~20s startup).").pack(side="left", padx=(0, 4))
        self._btn(right, "■ Stop", RED_DARK, RED, self._stop_backend, tip="Stop the ComfyUI backend and free all GPU VRAM & system RAM.").pack(side="left", padx=(0, 8))
        self._btn(right, "📦 Models", ACCENT_PURPLE, "#a78bfa", lambda: ModelManagerWindow(self, MODELS_DIR, CATALOG_FILE), tip="Open the Model Manager to download, pause/resume, verify, or delete models inside this portable folder.").pack(side="left", padx=(0, 4))
        self._btn(right, "📋 Logs", PANEL_ALT, BORDER, self._toggle_logs, tip="Show or hide the live ComfyUI backend log drawer at the bottom of the window.").pack(side="left", padx=(0, 4))
        self._btn(right, "⚙ Settings", PANEL_ALT, BORDER, self._open_settings, tip="Configure Prompt Extractor mode, Vision API URL, port, filenames, diagnostics, Lite export, and QA check.").pack(side="left", padx=(0, 4))
        self._btn(right, "🌐 Web UI", PANEL_ALT, ACCENT, lambda: webbrowser.open(self.comfy_url), tip="Open the full ComfyUI node-graph interface in your web browser.").pack(side="left")

        # Telemetry bar (#11)
        tele = tk.Frame(self, bg=PANEL, highlightbackground=BORDER, highlightthickness=1, padx=14, pady=4)
        tele.pack(fill="x", padx=12, pady=(0, 5))
        for var, color, tip in (
            (self.vram_var, "#7cb3ff", "Live GPU video memory used / total (MiB)."),
            (self.gpu_var, "#9de0ad", "Live GPU utilization (%) and temperature (°C)."),
            (self.ram_var, "#ffd27d", "Live system RAM used / total (GB)."),
            (self.vision_status_var, MUTED, "Status of the optional Vision API (e.g. Strata Qwen4). Falls back to offline BLIP-Large when offline."),
        ):
            lbl = tk.Label(tele, textvariable=var, font=("Consolas", 9), fg=color, bg=PANEL)
            lbl.pack(side="left", padx=(0, 20))
            add_tooltip(lbl, tip)
        root_lbl = tk.Label(tele, text=str(ROOT_DIR), font=("Consolas", 8), fg="#5c6578", bg=PANEL)
        root_lbl.pack(side="right")
        add_tooltip(root_lbl, "Current portable root folder. Move this whole folder to any drive or PC and run Start.bat.")

        # First-run banner (#9)
        self.banner_frame = tk.Frame(self, bg="#3b2f10", highlightbackground=AMBER, highlightthickness=1, padx=12, pady=5)
        self.banner_label = tk.Label(self.banner_frame, text="", font=("Segoe UI", 8, "bold"), fg="#ffd97d", bg="#3b2f10", anchor="w")
        self.banner_label.pack(side="left", fill="x", expand=True)
        self._btn(self.banner_frame, "Open Models", AMBER, "#ffd97d", lambda: ModelManagerWindow(self, MODELS_DIR, CATALOG_FILE), padx=8, pady=2, font_size=8).pack(side="right", padx=(8, 0))
        self._btn(self.banner_frame, "Dismiss", PANEL_ALT, BORDER, self.banner_frame.pack_forget, padx=8, pady=2, font_size=8).pack(side="right")

        # Main workspace
        self.main_frame = tk.Frame(self, bg=BG)
        self.main_frame.pack(fill="both", expand=True, padx=12, pady=(0, 6))

        # Left column — clean Tabbed Sidebar (no divider scrollbar!)
        left_panel = tk.Frame(self.main_frame, bg=PANEL, highlightbackground=BORDER, highlightthickness=1, width=468, padx=10, pady=8)
        left_panel.pack(side="left", fill="y", padx=(0, 10))
        left_panel.pack_propagate(False)

        self.nb = ttk.Notebook(left_panel)
        self.nb.pack(fill="both", expand=True)

        tab_create = tk.Frame(self.nb, bg=PANEL, padx=8, pady=8)
        tab_edit = tk.Frame(self.nb, bg=PANEL, padx=8, pady=8)
        tab_adv = tk.Frame(self.nb, bg=PANEL, padx=8, pady=8)
        self.nb.add(tab_create, text="Create")
        self.nb.add(tab_edit, text="Edit / I2I")
        self.nb.add(tab_adv, text="Advanced")

        # --- TAB 1: CREATE ---
        p_row = tk.Frame(tab_create, bg=PANEL)
        p_row.pack(fill="x", pady=(0, 6))
        tk.Label(p_row, text="Presets:", font=("Segoe UI", 8, "bold"), fg=MUTED, bg=PANEL).pack(side="left", padx=(0, 4))
        self.preset_cb = ttk.Combobox(p_row, textvariable=self.preset_var, width=20, state="readonly")
        self.preset_cb.pack(side="left", padx=(0, 4))
        self.preset_cb.bind("<<ComboboxSelected>>", lambda e: self._load_preset())
        add_tooltip(self.preset_cb, "Load a saved prompt & settings preset.")
        self._btn(p_row, "Save", PANEL_ALT, ACCENT, self._save_preset, padx=7, pady=2, font_size=8, tip="Save the current prompt and settings as a preset.").pack(side="left", padx=(0, 3))
        self._btn(p_row, "Del", PANEL_ALT, RED_DARK, self._delete_preset, padx=7, pady=2, font_size=8, tip="Delete the selected preset.").pack(side="left")
        self._btn(p_row, "History", PANEL_ALT, ACCENT, self._open_history, padx=7, pady=2, font_size=8, tip="Browse and reload your last 25 prompts & seeds.").pack(side="right")

        pr_hdr = tk.Frame(tab_create, bg=PANEL)
        pr_hdr.pack(fill="x")
        tk.Label(pr_hdr, text="Prompt", font=("Segoe UI", 9, "bold"), fg=TEXT, bg=PANEL).pack(side="left")
        self._btn(pr_hdr, "Clear", PANEL, BORDER, lambda: self.prompt_box.delete("1.0", "end"), padx=6, pady=0, font_size=7, tip="Clear the prompt box.").pack(side="right", padx=(4, 0))
        self.enhance_btn = self._btn(pr_hdr, "✨ Enhance", ACCENT_PURPLE, "#a78bfa", self._enhance_prompt, padx=7, pady=1, font_size=7, tip="Expand a short prompt into a rich detailed Qwen-Image 2.1 prompt using the Vision/LLM API (e.g. Strata).")
        self.enhance_btn.pack(side="right")

        self.prompt_box = tk.Text(tab_create, height=6, bg=PANEL_ALT, fg=TEXT, insertbackground=TEXT, font=("Segoe UI", 9), relief="flat", wrap="word", padx=8, pady=6, highlightbackground=BORDER, highlightthickness=1)
        self.prompt_box.pack(fill="x", pady=(3, 6))
        self.prompt_box.insert("1.0", "A cinematic photorealistic portrait of a traveler standing on a sunlit cliff overlooking the Aegean Sea, crisp detail, natural skin texture, golden hour.")
        add_tooltip(self.prompt_box, "Describe what you want to generate or edit.")

        # Style Chips (#4)
        chips_lbl = tk.Label(tab_create, text="Quick Style Chips (click to add/remove):", font=("Segoe UI", 7, "bold"), fg=MUTED, bg=PANEL)
        chips_lbl.pack(anchor="w")
        chips_row1 = tk.Frame(tab_create, bg=PANEL)
        chips_row1.pack(fill="x", pady=(2, 2))
        chips_row2 = tk.Frame(tab_create, bg=PANEL)
        chips_row2.pack(fill="x", pady=(0, 7))
        for idx, (label, tag) in enumerate([
            ("Photorealistic", "photorealistic, ultra detailed, natural skin texture"),
            ("Cinematic", "cinematic lighting, shallow depth of field, film grain"),
            ("Anime", "anime style, vibrant colors, crisp lineart"),
            ("Portrait", "studio portrait, sharp eyes, soft key light"),
            ("3D Render", "3D render, octane render, global illumination"),
            ("Oil Painting", "oil painting style, expressive brushstrokes, canvas texture"),
            ("Golden Hour", "golden hour warm sunlight, soft long shadows"),
        ]):
            row = chips_row1 if idx < 4 else chips_row2
            self._btn(row, label, PANEL_ALT, ACCENT, lambda t=tag: self._toggle_style_chip(t), padx=7, pady=2, font_size=7, tip=f"Toggle style: {tag}").pack(side="left", padx=(0, 4))

        tk.Label(tab_create, text="Negative Prompt (optional)", font=("Segoe UI", 8, "bold"), fg=MUTED, bg=PANEL).pack(anchor="w")
        self.neg_box = tk.Text(tab_create, height=2, bg=PANEL_ALT, fg=TEXT, insertbackground=TEXT, font=("Segoe UI", 9), relief="flat", wrap="word", padx=8, pady=4, highlightbackground=BORDER, highlightthickness=1)
        self.neg_box.pack(fill="x", pady=(2, 8))
        add_tooltip(self.neg_box, "Optional: things to avoid. Works best in Best (35 steps) mode where CFG > 1.")

        mode_row = tk.Frame(tab_create, bg=PANEL)
        mode_row.pack(fill="x", pady=(0, 7))
        rb8 = ttk.Radiobutton(mode_row, text="Fast (8 steps)", variable=self.mode_var, value="turbo8", command=self._on_mode_change)
        rb8.pack(side="left", padx=(0, 8))
        add_tooltip(rb8, "Recommended daily mode: 8-step Turbo LoRA at CFG 1.0 (~30s at 1024×1024).")
        rb4 = ttk.Radiobutton(mode_row, text="Draft (4 steps)", variable=self.mode_var, value="turbo4", command=self._on_mode_change)
        rb4.pack(side="left", padx=(0, 8))
        add_tooltip(rb4, "Fastest preview mode: 4-step Turbo LoRA at CFG 1.0.")
        rb35 = ttk.Radiobutton(mode_row, text="Best (35 steps)", variable=self.mode_var, value="std35", command=self._on_mode_change)
        rb35.pack(side="left")
        add_tooltip(rb35, "Highest quality without Turbo LoRA: 35 steps at CFG 5.0.")

        ar_row = tk.Frame(tab_create, bg=PANEL)
        ar_row.pack(fill="x", pady=(0, 8))
        tk.Label(ar_row, text="Ratio:", font=("Segoe UI", 8, "bold"), fg=MUTED, bg=PANEL).pack(side="left", padx=(0, 4))
        for label, sz, tip in (
            ("1:1", "1024x1024", "Square 1024×1024"),
            ("3:4", "896x1152", "Portrait 896×1152"),
            ("4:3", "1152x896", "Landscape 1152×896"),
            ("9:16", "720x1280", "Vertical 720×1280"),
            ("16:9", "1280x720", "Widescreen 1280×720"),
        ):
            self._btn(ar_row, label, PANEL_ALT, ACCENT, lambda s=sz: self.size_var.set(s), padx=6, pady=2, font_size=8, tip=tip).pack(side="left", padx=(0, 3))
        self._btn(ar_row, "Match Ref", PANEL_ALT, ACCENT_PURPLE, self._match_ref_ratio, padx=6, pady=2, font_size=8, tip="Match first reference image aspect ratio.").pack(side="right")

        out_frame = tk.Frame(tab_create, bg=PANEL_ALT, highlightbackground=BORDER, highlightthickness=1, padx=8, pady=5)
        out_frame.pack(fill="x", pady=(0, 8))
        tk.Label(out_frame, text="Output Folder", font=("Segoe UI", 8, "bold"), fg=MUTED, bg=PANEL_ALT).pack(anchor="w")
        out_row = tk.Frame(out_frame, bg=PANEL_ALT)
        out_row.pack(fill="x", pady=(2, 0))
        e_out = tk.Entry(out_row, textvariable=self.output_dir_var, state="readonly", readonlybackground=PANEL, fg=TEXT, font=("Consolas", 8), relief="flat")
        e_out.pack(side="left", fill="x", expand=True, padx=(0, 6))
        add_tooltip(e_out, "Generated images are saved here. Subfolders inside the portable root stay relative on any drive.")
        self._btn(out_row, "Change...", PANEL, ACCENT, self._pick_output_dir, padx=7, pady=2, font_size=8, tip="Choose a different output folder.").pack(side="right")

        # --- TAB 2: EDIT / I2I ---
        self.ref_frame = tk.Frame(tab_edit, bg=DROP_BG, highlightbackground=ACCENT, highlightthickness=1, padx=10, pady=10)
        self.ref_frame.pack(fill="x", pady=(0, 10))
        self.ref_title_lbl = tk.Label(self.ref_frame, text="Reference Images (I2I • Up to 4 • Drag & Drop)", font=("Segoe UI", 9, "bold"), fg=TEXT, bg=DROP_BG)
        self.ref_title_lbl.pack(anchor="w")
        tk.Label(self.ref_frame, textvariable=self.ref_count_var, font=("Segoe UI", 8), fg=MUTED, bg=DROP_BG).pack(anchor="w")
        self.ref_strip = tk.Frame(self.ref_frame, bg=DROP_BG, height=74)
        self.ref_strip.pack(fill="x", pady=(8, 8))
        ref_btns = tk.Frame(self.ref_frame, bg=DROP_BG)
        ref_btns.pack(fill="x")
        self._btn(ref_btns, "Add Image...", PANEL, ACCENT, self._pick_ref_images, padx=8, pady=4, font_size=8, tip="Pick reference images (or drag & drop anywhere onto the window).").pack(side="left", padx=(0, 5))
        self.describe_btn = self._btn(ref_btns, "🔍 Extract Prompt", ACCENT_PURPLE, "#a78bfa", self._describe_image, padx=8, pady=4, font_size=8, tip="Analyze first reference image and write a reproduction prompt (Vision API or offline BLIP-Large).")
        self.describe_btn.pack(side="left", padx=(0, 5))
        self._btn(ref_btns, "Clear All", PANEL, BORDER, self._clear_ref_images, padx=8, pady=4, font_size=8, tip="Remove all reference images.").pack(side="left")

        d_card = tk.Frame(tab_edit, bg=PANEL_ALT, highlightbackground=BORDER, highlightthickness=1, padx=10, pady=8)
        d_card.pack(fill="x", pady=(0, 8))
        d_row = tk.Frame(d_card, bg=PANEL_ALT)
        d_row.pack(fill="x")
        tk.Label(d_row, text="Edit Strength (Denoise):", font=("Segoe UI", 9, "bold"), fg=TEXT, bg=PANEL_ALT).pack(side="left")
        self.denoise_lbl = tk.Label(d_row, text="1.00", font=("Consolas", 9), fg=ACCENT, bg=PANEL_ALT)
        self.denoise_lbl.pack(side="right")
        sc_d = tk.Scale(d_card, from_=0.1, to=1.0, resolution=0.05, orient="horizontal", variable=self.denoise_var, command=lambda v: self.denoise_lbl.configure(text=f"{float(v):.2f}"), bg=PANEL_ALT, fg=TEXT, troughcolor=PANEL, highlightthickness=0, showvalue=False)
        sc_d.pack(fill="x", pady=(4, 2))
        add_tooltip(sc_d, "1.00 = full transform/edit; lower values preserve more of the starting latent.")

        rr_row = tk.Frame(d_card, bg=PANEL_ALT)
        rr_row.pack(fill="x", pady=(4, 0))
        tk.Label(rr_row, text="Reference Resolution:", font=("Segoe UI", 8, "bold"), fg=MUTED, bg=PANEL_ALT).pack(side="left")
        cb_rr = ttk.Combobox(rr_row, textvariable=self.ref_res_var, values=["512", "768", "1024", "1536"], width=6, state="readonly")
        cb_rr.pack(side="right")
        add_tooltip(cb_rr, "Target size used when encoding reference images. Lower = faster & less VRAM.")

        self._btn(tab_edit, "⇄ Open Before / After Wipe Compare", PANEL_ALT, ACCENT_PURPLE, self._open_compare, padx=10, pady=7, font_size=9, tip="Compare your first reference image and latest output with an interactive wipe slider.").pack(fill="x", pady=(4, 0))

        # --- TAB 3: ADVANCED ---
        msel = tk.Frame(tab_adv, bg=PANEL_ALT, highlightbackground=BORDER, highlightthickness=1, padx=10, pady=8)
        msel.pack(fill="x", pady=(0, 10))
        tk.Label(msel, text="Active Model:", font=("Segoe UI", 8, "bold"), fg=MUTED, bg=PANEL_ALT).grid(row=0, column=0, sticky="w", padx=(0, 6))
        self.unet_cb = ttk.Combobox(msel, textvariable=self.unet_var, state="readonly")
        self.unet_cb.grid(row=0, column=1, sticky="ew")
        self.unet_cb.bind("<<ComboboxSelected>>", lambda e: self._save_config())
        add_tooltip(self.unet_cb, "Active diffusion model in models/diffusion_models/.")
        tk.Label(msel, text="Encoder:", font=("Segoe UI", 8, "bold"), fg=MUTED, bg=PANEL_ALT).grid(row=1, column=0, sticky="w", padx=(0, 6), pady=(5, 0))
        self.clip_cb = ttk.Combobox(msel, textvariable=self.clip_var, state="readonly")
        self.clip_cb.grid(row=1, column=1, sticky="ew", pady=(5, 0))
        self.clip_cb.bind("<<ComboboxSelected>>", lambda e: self._save_config())
        add_tooltip(self.clip_cb, "Active text encoder in models/text_encoders/.")
        msel.columnconfigure(1, weight=1)

        adv_card = tk.Frame(tab_adv, bg=PANEL_ALT, highlightbackground=BORDER, highlightthickness=1, padx=10, pady=10)
        adv_card.pack(fill="x")
        grid = tk.Frame(adv_card, bg=PANEL_ALT)
        grid.pack(fill="x")
        for r, (lbl_t, widget_fn) in enumerate([
            ("Output Size (WxH):", lambda p: (tk.Entry(p, textvariable=self.size_var, width=14, bg=PANEL, fg=TEXT, insertbackground=TEXT, relief="flat"), "Output resolution (rounded to multiples of 32).")),
            ("Batch Count (1–8):", lambda p: (ttk.Combobox(p, textvariable=self.batch_var, values=["1", "2", "3", "4", "6", "8"], width=8, state="readonly"), "Number of variations to render in one click.")),
            ("Sampling Steps:", lambda p: (tk.Entry(p, textvariable=self.steps_var, width=10, bg=PANEL, fg=TEXT, insertbackground=TEXT, relief="flat"), "8 for Fast, 4 for Draft, 25–35 for Best.")),
            ("CFG Guidance:", lambda p: (tk.Entry(p, textvariable=self.cfg_var, width=10, bg=PANEL, fg=TEXT, insertbackground=TEXT, relief="flat"), "1.0 for Turbo, 4.0–6.0 for Standard 35-step.")),
        ]):
            tk.Label(grid, text=lbl_t, font=("Segoe UI", 9), fg=MUTED, bg=PANEL_ALT).grid(row=r, column=0, sticky="w", pady=5)
            w, tip = widget_fn(grid)
            w.grid(row=r, column=1, sticky="e", pady=5)
            add_tooltip(w, tip)
        tk.Label(grid, text="Seed (-1 = random):", font=("Segoe UI", 9), fg=MUTED, bg=PANEL_ALT).grid(row=4, column=0, sticky="w", pady=5)
        s_row = tk.Frame(grid, bg=PANEL_ALT)
        s_row.grid(row=4, column=1, sticky="e", pady=5)
        e_sd = tk.Entry(s_row, textvariable=self.seed_var, width=11, bg=PANEL, fg=TEXT, insertbackground=TEXT, relief="flat")
        e_sd.pack(side="left")
        add_tooltip(e_sd, "Use -1 for random seed or a fixed integer to reproduce an image.")
        self._btn(s_row, "↺", PANEL, ACCENT, self._reuse_last_seed, padx=5, pady=1, font_size=8, tip="Reuse the seed from the last generation.").pack(side="left", padx=(3, 0))
        grid.columnconfigure(1, weight=1)

        # --- PINNED BOTTOM ACTION AREA (always visible across all 3 tabs!) ---
        bot = tk.Frame(left_panel, bg=PANEL, pady=4)
        bot.pack(fill="x", side="bottom")
        gen_row = tk.Frame(bot, bg=PANEL)
        gen_row.pack(fill="x", pady=(2, 4))
        self.gen_btn = self._btn(gen_row, "✨  Generate", ACCENT, ACCENT_HOVER, self._generate, padx=12, pady=9, font_size=11, tip="Generate image(s). Offers to auto-start ComfyUI if offline.")
        self.gen_btn.pack(side="left", fill="x", expand=True, padx=(0, 4))
        self.cancel_btn = self._btn(gen_row, "Cancel", RED_DARK, RED, self._cancel_generation, padx=12, pady=9, tip="Cancel the running generation.")
        self.cancel_btn.configure(state="disabled")
        self.cancel_btn.pack(side="right")

        self.prog_bar = ttk.Progressbar(bot, mode="determinate", maximum=100)
        self.prog_bar.pack(fill="x", pady=(0, 2))
        tk.Label(bot, textvariable=self.prog_text_var, font=("Consolas", 8), fg=GREEN, bg=PANEL).pack(anchor="w")

        util_row = tk.Frame(bot, bg=PANEL)
        util_row.pack(fill="x", pady=(4, 2))
        self._btn(util_row, "📂 Output", PANEL_ALT, BORDER, self._open_output, padx=5, pady=4, font_size=8, tip="Open output folder in Explorer.").pack(side="left", expand=True, fill="x", padx=(0, 2))
        self._btn(util_row, "🖼 Gallery", PANEL_ALT, ACCENT, lambda: GalleryGridWindow(self, self.output_dir, self._add_ref_image, self._restore_from_png), padx=5, pady=4, font_size=8, tip="Open full-window Gallery grid with search filter, zoom, prompt restore, and delete.").pack(side="left", expand=True, fill="x", padx=2)
        self._btn(util_row, "⇄ Compare", PANEL_ALT, ACCENT_PURPLE, self._open_compare, padx=5, pady=4, font_size=8, tip="Interactive Before/After wipe slider comparison.").pack(side="left", expand=True, fill="x", padx=(2, 0))
        tk.Label(bot, textvariable=self.gen_status_var, font=("Segoe UI", 8), fg=AMBER, bg=PANEL, wraplength=430, justify="left").pack(anchor="w", pady=(2, 0))

        # Right column: Preview + Gallery
        right_col = tk.Frame(self.main_frame, bg=BG)
        right_col.pack(side="right", fill="both", expand=True)

        prev = tk.Frame(right_col, bg=PANEL, highlightbackground=BORDER, highlightthickness=1)
        prev.pack(fill="both", expand=True, pady=(0, 8))
        self.preview_label = tk.Label(
            prev,
            text="Quick Start\n\n1. Click  ▶ Start  to launch the backend (~20s)\n2. Type a prompt — or drag & drop an image here\n3. Click  ✨ Generate\n\nTip: Hover over any button or option to see what it does.",
            font=("Segoe UI", 11),
            fg=MUTED,
            bg="#090b0f",
            justify="center",
            cursor="hand2",
        )
        self.preview_label.pack(fill="both", expand=True, padx=8, pady=8)
        self.preview_label.bind("<Button-1>", lambda e: self._open_zoom())
        add_tooltip(self.preview_label, "Click to open the full-resolution zoom & pan viewer.")

        gal_wrap = tk.Frame(right_col, bg=PANEL, highlightbackground=BORDER, highlightthickness=1, height=116, padx=8, pady=6)
        gal_wrap.pack(fill="x")
        gal_wrap.pack_propagate(False)
        gal_hdr = tk.Frame(gal_wrap, bg=PANEL)
        gal_hdr.pack(fill="x")
        tk.Label(gal_hdr, text="Recent Outputs (Right-click for actions)", font=("Segoe UI", 8, "bold"), fg=MUTED, bg=PANEL).pack(side="left")
        self._btn(gal_hdr, "Refresh", PANEL_ALT, BORDER, self._refresh_gallery, padx=6, pady=1, font_size=7).pack(side="right")

        self.gal_canvas = tk.Canvas(gal_wrap, bg=PANEL, highlightthickness=0, height=82)
        g_hsb = tk.Scrollbar(gal_wrap, orient="horizontal", command=self.gal_canvas.xview)
        self.gal_inner = tk.Frame(self.gal_canvas, bg=PANEL)
        self.gal_inner.bind("<Configure>", lambda e: self.gal_canvas.configure(scrollregion=self.gal_canvas.bbox("all")))
        self.gal_canvas.create_window((0, 0), window=self.gal_inner, anchor="nw")
        self.gal_canvas.configure(xscrollcommand=g_hsb.set)
        self.gal_canvas.pack(fill="x", expand=True)
        g_hsb.pack(fill="x")

        # Collapsible Inline Backend Log Drawer (#7)
        self.log_drawer = tk.Frame(self, bg=PANEL, highlightbackground=BORDER, highlightthickness=1, height=150)
        l_hdr = tk.Frame(self.log_drawer, bg=PANEL_ALT, padx=10, pady=3)
        l_hdr.pack(fill="x")
        tk.Label(l_hdr, text="Backend Log (logs/backend.log)", font=("Segoe UI", 8, "bold"), fg=MUTED, bg=PANEL_ALT).pack(side="left")
        self._btn(l_hdr, "Open Folder", PANEL, BORDER, lambda: os.startfile(str(LOGS_DIR)), padx=6, pady=1, font_size=7).pack(side="right", padx=(4, 0))
        self._btn(l_hdr, "Clear View", PANEL, BORDER, self._clear_log_view, padx=6, pady=1, font_size=7).pack(side="right")
        self.log_text = tk.Text(self.log_drawer, bg="#090b0f", fg="#cbd5e1", font=("Consolas", 8), relief="flat", wrap="word", height=7, state="disabled")
        self.log_text.pack(fill="both", expand=True, padx=6, pady=4)

    def _toggle_advanced(self):
        self.adv_open = not self.adv_open
        if self.adv_open:
            self.adv_frame.pack(fill="x", pady=(0, 7), after=self.adv_toggle_btn)
            self.adv_toggle_btn.configure(text="▾ Advanced Settings (Size, Batch, Steps, CFG, Seed, Denoise)")
        else:
            self.adv_frame.pack_forget()
            self.adv_toggle_btn.configure(text="▸ Advanced Settings (Size, Batch, Steps, CFG, Seed, Denoise)")

    def _toggle_logs(self):
        self.log_open = not self.log_open
        if self.log_open:
            self.log_drawer.pack(fill="x", padx=12, pady=(0, 10))
            self.log_offset = 0
            self._clear_log_view()
        else:
            self.log_drawer.pack_forget()

    def _clear_log_view(self):
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.configure(state="disabled")

    def _tail_log_loop(self):
        if self.log_open and BACKEND_LOG.exists():
            try:
                size = BACKEND_LOG.stat().st_size
                if size < self.log_offset:
                    self.log_offset = 0
                if size > self.log_offset:
                    with BACKEND_LOG.open("r", encoding="utf-8", errors="replace") as f:
                        f.seek(self.log_offset if self.log_offset > 0 else max(0, size - 8192))
                        chunk = f.read()
                        self.log_offset = f.tell()
                    if chunk:
                        self.log_text.configure(state="normal")
                        self.log_text.insert("end", chunk)
                        self.log_text.see("end")
                        self.log_text.configure(state="disabled")
            except OSError:
                pass
        self.after(500, self._tail_log_loop)

    # ------------------------------------------------------------------
    # WebSocket Live Progress (#4)
    # ------------------------------------------------------------------
    def _start_ws(self):
        if self.ws_client:
            self.ws_client.stop()
        try:
            port_int = int(self.port)
        except ValueError:
            port_int = 8188
        self.ws_client = MiniWebSocketClient("127.0.0.1", port_int, self.client_id, self._on_ws_event)
        self.ws_client.start()

    def _on_ws_event(self, msg_type: str, data: dict):
        if msg_type == "progress":
            val = int(data.get("value", 0))
            mx = max(1, int(data.get("max", 1)))
            self.ws_step_info = (val, mx)
            pct = (val / mx) * 100.0
            el = max(0.1, time.perf_counter() - self.step_start_ts) if self.step_start_ts else 0.0
            eta = (el / max(1, val)) * max(0, mx - val) if val > 0 else 0.0
            txt = f"Step {val}/{mx} ({pct:.0f}%) • ETA ~{eta:.0f}s"
            self.after(0, lambda p=pct, t=txt: (self.prog_bar.configure(value=p), self.prog_text_var.set(t)))
        elif msg_type == "executing" and data.get("node") == "10":
            self.after(0, lambda: self.prog_text_var.set("Decoding image (VAE)..."))

    # ------------------------------------------------------------------
    # Zoom & Compare (#3)
    # ------------------------------------------------------------------
    def _open_zoom(self):
        if self.last_output_path and self.last_output_path.exists():
            ZoomImageWindow(self, self.last_output_path)

    def _open_compare(self):
        if not self.ref_images:
            messagebox.showinfo("Compare", "Add a reference image first.")
            return
        if not self.last_output_path or not self.last_output_path.exists():
            messagebox.showinfo("Compare", "Generate an image first.")
            return
        CompareWindow(self, Path(self.ref_images[0]), self.last_output_path)

    # ------------------------------------------------------------------
    # First-Run Check (#9)
    # ------------------------------------------------------------------
    def _run_first_run_check(self):
        notices = check_environment(ROOT_DIR, MODELS_DIR)
        if notices:
            self.banner_label.configure(text="⚠ " + "  |  ".join(notices))
            self.banner_frame.pack(fill="x", padx=12, pady=(0, 5), before=self.main_frame)

    # ------------------------------------------------------------------
    # Presets & History
    # ------------------------------------------------------------------
    def _refresh_preset_dropdown(self):
        self.preset_cb.configure(values=sorted(self.presets.keys()))

    def _save_preset(self):
        name = simpledialog.askstring("Save Preset", "Enter preset name:", parent=self)
        if not name or not name.strip():
            return
        name = name.strip()
        self.presets[name] = {
            "prompt": self.prompt_box.get("1.0", "end").strip(),
            "negative_prompt": self.neg_box.get("1.0", "end").strip(),
            "size": self.size_var.get(),
            "mode": self.mode_var.get(),
            "steps": self.steps_var.get(),
            "cfg": self.cfg_var.get(),
        }
        save_json(PRESETS_FILE, self.presets)
        self._refresh_preset_dropdown()
        self.preset_var.set(name)
        self.gen_status_var.set(f"Saved preset '{name}'.")

    def _load_preset(self):
        p = self.presets.get(self.preset_var.get())
        if not p:
            return
        self.prompt_box.delete("1.0", "end")
        self.prompt_box.insert("1.0", p.get("prompt", ""))
        self.neg_box.delete("1.0", "end")
        self.neg_box.insert("1.0", p.get("negative_prompt", ""))
        if p.get("size"):
            self.size_var.set(p["size"])
        if p.get("mode"):
            self.mode_var.set(p["mode"])
        if p.get("steps"):
            self.steps_var.set(str(p["steps"]))
        if p.get("cfg"):
            self.cfg_var.set(str(p["cfg"]))

    def _delete_preset(self):
        name = self.preset_var.get()
        if name in self.presets and messagebox.askyesno("Delete Preset", f"Delete preset '{name}'?"):
            del self.presets[name]
            save_json(PRESETS_FILE, self.presets)
            self.preset_var.set("")
            self._refresh_preset_dropdown()

    def _record_history(self, prompt, neg, seed, size, steps, cfg):
        self.history.insert(0, {"ts": time.strftime("%Y-%m-%d %H:%M"), "prompt": prompt, "negative_prompt": neg, "seed": seed, "size": size, "steps": steps, "cfg": cfg})
        self.history = self.history[:25]
        save_json(HISTORY_FILE, self.history)

    def _open_history(self):
        win = tk.Toplevel(self)
        win.title("Prompt History (Last 25)")
        win.geometry("700x420")
        win.configure(bg=BG)
        win.transient(self)
        lb = tk.Listbox(win, bg=PANEL, fg=TEXT, selectbackground=ACCENT, font=("Consolas", 9), relief="flat")
        lb.pack(fill="both", expand=True, padx=10, pady=10)
        for h in self.history:
            lb.insert("end", f"[{h['ts']}] seed={h['seed']} ({h['size']})  {h['prompt'].replace(chr(10), ' ')[:65]}")

        def load_sel():
            sel = lb.curselection()
            if not sel:
                return
            h = self.history[sel[0]]
            self.prompt_box.delete("1.0", "end")
            self.prompt_box.insert("1.0", h["prompt"])
            self.neg_box.delete("1.0", "end")
            self.neg_box.insert("1.0", h.get("negative_prompt", ""))
            self.seed_var.set(str(h["seed"]))
            self.size_var.set(h["size"])
            self.steps_var.set(str(h["steps"]))
            self.cfg_var.set(str(h["cfg"]))
            win.destroy()

        tk.Button(win, text="Load Selected", command=load_sel, bg=ACCENT, fg="#fff", relief="flat", padx=12, pady=6).pack(pady=(0, 10))

    def _reuse_last_seed(self):
        if self.last_seed is not None:
            self.seed_var.set(str(self.last_seed))

    # ------------------------------------------------------------------
    # Gallery with Right-Click Context Menu (#2)
    # ------------------------------------------------------------------
    def _refresh_gallery(self):
        for w in self.gal_inner.winfo_children():
            w.destroy()
        self.gallery_photos.clear()
        if not self.output_dir.exists():
            return
        files = sorted([p for p in self.output_dir.iterdir() if p.is_file() and p.suffix.lower() in IMAGE_EXTS], key=lambda p: p.stat().st_mtime, reverse=True)[:24]
        for p in files:
            if HAS_PIL:
                try:
                    with Image.open(p) as im:
                        im.thumbnail((72, 72), Image.LANCZOS)
                        photo = ImageTk.PhotoImage(im.copy())
                    self.gallery_photos.append(photo)
                    b = tk.Button(self.gal_inner, image=photo, bg=PANEL_ALT, relief="flat", command=lambda fp=p: self._preview_file(fp), cursor="hand2")
                    b.bind("<Button-3>", lambda e, fp=p: self._gallery_menu(e, fp))
                    b.pack(side="left", padx=3, pady=2)
                except Exception:
                    pass

    def _gallery_menu(self, event, path: Path):
        m = tk.Menu(self, tearoff=0, bg=PANEL_ALT, fg=TEXT, activebackground=ACCENT)
        m.add_command(label="Open Full Zoom", command=lambda: ZoomImageWindow(self, path))
        m.add_command(label="Open in Explorer", command=lambda: subprocess.Popen(["explorer", "/select,", str(path)]))
        m.add_command(label="Use as Reference (I2I)", command=lambda: self._add_ref_image(str(path)))
        m.add_command(label="Restore Prompt & Settings", command=lambda: self._restore_from_png(path))
        m.add_separator()
        m.add_command(label="Delete Image", command=lambda: self._delete_output_image(path))
        m.tk_popup(event.x_root, event.y_root)

    def _restore_from_png(self, path: Path):
        meta = extract_comfy_metadata(path)
        if meta:
            self._apply_metadata(meta, path.name)
        else:
            messagebox.showinfo("No Metadata", f"'{path.name}' has no embedded ComfyUI metadata.")

    def _delete_output_image(self, path: Path):
        if messagebox.askyesno("Delete Image", f"Delete '{path.name}'?"):
            path.unlink(missing_ok=True)
            self._refresh_gallery()

    def _preview_file(self, path: Path):
        if path.exists():
            self.last_output_path = path
            self._show_image_bytes(path.read_bytes(), path)

    # ------------------------------------------------------------------
    # Drag & Drop with Glow Feedback (#2)
    # ------------------------------------------------------------------
    def _enable_drag_and_drop(self):
        if not HAS_DND:
            return
        try:
            self.drop_target_register(DND_FILES)
            self.dnd_bind("<<DropEnter>>", lambda e: self._set_drop_glow(True))
            self.dnd_bind("<<DropLeave>>", lambda e: self._set_drop_glow(False))
            self.dnd_bind("<<Drop>>", self._on_dnd_event)
        except Exception as exc:
            self.gen_status_var.set(f"Drag & drop warning: {exc}")

    def _set_drop_glow(self, active: bool):
        bg = DROP_GLOW if active else DROP_BG
        border = GREEN if active else ACCENT
        self.ref_frame.configure(bg=bg, highlightbackground=border, highlightthickness=2 if active else 1)
        self.ref_title_lbl.configure(bg=bg, text="⬇ Release to drop image!" if active else "Reference Images (I2I • Up to 4 • Drag & Drop)")
        self.ref_strip.configure(bg=bg)

    def _on_dnd_event(self, event):
        self._set_drop_glow(False)
        try:
            files = list(self.tk.splitlist(event.data or ""))
        except Exception:
            files = [event.data.strip("{}")] if event.data else []
        self._handle_dropped_files(files)

    def _handle_dropped_files(self, files: list[str]):
        imgs = [Path(f) for f in files if Path(f).is_file() and Path(f).suffix.lower() in IMAGE_EXTS]
        if not imgs:
            messagebox.showwarning("Unsupported File", "Please drop image files (.png, .jpg, .jpeg, .webp, .bmp).")
            return
        if len(imgs) == 1 and imgs[0].suffix.lower() == ".png":
            meta = extract_comfy_metadata(imgs[0])
            if meta:
                ans = messagebox.askyesnocancel(
                    "Image Metadata Detected",
                    f"'{imgs[0].name}' contains ComfyUI generation settings.\n\n"
                    "YES = Restore Prompt / Seed / Steps / CFG / Size\n"
                    "NO = Add as Reference Image (I2I)\nCancel = Ignore",
                )
                if ans is True:
                    self._apply_metadata(meta, imgs[0].name)
                    return
                elif ans is None:
                    return
        for p in imgs:
            self._add_ref_image(str(p))

    def _apply_metadata(self, meta: dict, name: str):
        self.prompt_box.delete("1.0", "end")
        self.prompt_box.insert("1.0", meta.get("prompt", ""))
        self.neg_box.delete("1.0", "end")
        self.neg_box.insert("1.0", meta.get("negative_prompt", ""))
        if meta.get("seed") is not None:
            self.seed_var.set(str(meta["seed"]))
        if meta.get("steps") is not None:
            self.steps_var.set(str(meta["steps"]))
        if meta.get("cfg") is not None:
            self.cfg_var.set(str(meta["cfg"]))
        if meta.get("denoise") is not None:
            self.denoise_var.set(float(meta["denoise"]))
            self.denoise_lbl.configure(text=f"{float(meta['denoise']):.2f}")
        if meta.get("width") and meta.get("height"):
            self.size_var.set(f"{meta['width']}x{meta['height']}")
        self.gen_status_var.set(f"Restored settings from {name}.")

    def _add_ref_image(self, path: str):
        if len(self.ref_images) >= 4:
            messagebox.showinfo("Reference Limit", "Up to 4 reference images supported.")
            return
        if path not in self.ref_images:
            self.ref_images.append(path)
            self._render_ref_strip()
            self.gen_status_var.set(f"Added reference: {Path(path).name}")

    def _remove_ref_image(self, path: str):
        if path in self.ref_images:
            self.ref_images.remove(path)
            self._render_ref_strip()

    def _clear_ref_images(self):
        self.ref_images.clear()
        self._render_ref_strip()

    def _render_ref_strip(self):
        for w in self.ref_strip.winfo_children():
            w.destroy()
        self.ref_thumb_photos.clear()
        self.ref_count_var.set(f"{len(self.ref_images)} / 4 reference images (drag & drop anywhere)")
        if not self.ref_images:
            tk.Label(self.ref_strip, text="Drop image(s) here or click 'Add Image...'", fg=MUTED, bg=DROP_BG, font=("Segoe UI", 8)).pack(side="left", pady=16, padx=6)
            return
        for p in self.ref_images:
            card = tk.Frame(self.ref_strip, bg=PANEL_ALT, padx=2, pady=2)
            card.pack(side="left", padx=(0, 6))
            if HAS_PIL:
                try:
                    with Image.open(p) as im:
                        im.thumbnail((52, 52), Image.LANCZOS)
                        ph = ImageTk.PhotoImage(im.copy())
                    self.ref_thumb_photos.append(ph)
                    lbl = tk.Label(card, image=ph, bg=PANEL_ALT, cursor="hand2")
                    lbl.bind("<Button-3>", lambda e, fp=p: self._ref_menu(e, fp))
                    lbl.pack()
                except Exception:
                    tk.Label(card, text="IMG", bg=PANEL_ALT, fg=TEXT, width=7, height=3).pack()
            tk.Button(card, text="×", command=lambda fp=p: self._remove_ref_image(fp), bg=RED_DARK, fg=TEXT, relief="flat", font=("Segoe UI", 7, "bold"), padx=4, pady=0, cursor="hand2").pack(fill="x")

    def _ref_menu(self, event, path: str):
        m = tk.Menu(self, tearoff=0, bg=PANEL_ALT, fg=TEXT, activebackground=ACCENT)
        m.add_command(label="Open Full Zoom", command=lambda: ZoomImageWindow(self, Path(path)))
        m.add_command(label="Extract Prompt", command=self._describe_image)
        m.add_command(label="Remove", command=lambda: self._remove_ref_image(path))
        m.tk_popup(event.x_root, event.y_root)

    def _pick_ref_images(self):
        for p in filedialog.askopenfilenames(title="Select Reference Image(s)", filetypes=[("Image files", "*.png *.jpg *.jpeg *.webp *.bmp")]):
            self._add_ref_image(p)

    def _match_ref_ratio(self):
        if not self.ref_images or not HAS_PIL:
            messagebox.showinfo("Match Reference", "Add a reference image first.")
            return
        with Image.open(self.ref_images[0]) as im:
            w, h = im.size
        scale = 1024.0 / max(w, h)
        self.size_var.set(f"{round32(int(w * scale))}x{round32(int(h * scale))}")

    # ------------------------------------------------------------------
    # Prompt Extractor (API / Local Offline BLIP)
    # ------------------------------------------------------------------
    def _describe_image(self):
        if self.describing:
            return
        if not self.ref_images:
            messagebox.showinfo("Extract Prompt", "Add or drop a reference image first.")
            return
        img_path = self.ref_images[0]
        mode = self.extractor_mode.get()
        self.describing = True
        self.describe_btn.configure(state="disabled", text="⏳ Analyzing...")

        def worker():
            try:
                use_api = mode == "api" or (mode == "auto" and is_up(f"{self.vision_base}/models"))
                t0 = time.perf_counter()
                if use_api:
                    models = (http_json(f"{self.vision_base}/models", timeout=3.0).get("data") or [])
                    model_id = models[0].get("id") if models else "qwen4-35b-a3b-balanced"
                    data_url = encode_image_data_url(img_path, max_side=1024)
                    payload = {
                        "model": model_id,
                        "messages": [
                            {"role": "system", "content": "Write ONE detailed natural-language English prompt to reproduce this image in Qwen-Image 2.1. Describe subject, pose, clothing, lighting, camera angle, background, and style. Output ONLY the prompt."},
                            {"role": "user", "content": [{"type": "text", "text": "Describe this image as a generation prompt."}, {"type": "image_url", "image_url": {"url": data_url}}]},
                        ],
                        "max_tokens": 350,
                        "temperature": 0.2,
                    }
                    res = http_json(f"{self.vision_base}/chat/completions", payload, timeout=120.0)
                    text = ((res.get("choices") or [{}])[0].get("message", {}).get("content") or "").strip()
                    src = f"Vision API ({model_id})"
                else:
                    self.after(0, lambda: self.gen_status_var.set("Running local offline captioner (first run downloads into models/captioners)..."))
                    proc = subprocess.run([str(COMFY_PY), str(CAPTION_HELPER), "--image", img_path, "--cache-dir", str(CAPTION_CACHE)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", timeout=300, creationflags=CREATE_NO_WINDOW)
                    if proc.returncode != 0:
                        raise RuntimeError(proc.stderr.strip() or f"Captioner exited {proc.returncode}")
                    text = proc.stdout.strip().splitlines()[-1].strip()
                    src = "Local Captioner (BLIP-Large)"
                if not text:
                    raise RuntimeError("Empty prompt returned.")
                elapsed = time.perf_counter() - t0
                self.after(0, lambda t=text, e=elapsed, s=src: (self.prompt_box.delete("1.0", "end"), self.prompt_box.insert("1.0", t), self.gen_status_var.set(f"Extracted in {e:.1f}s via {s}.")))
            except Exception as exc:
                self.after(0, lambda e=exc: (self.gen_status_var.set(f"Extract failed: {e}"), messagebox.showwarning("Prompt Extraction Failed", str(e))))
            finally:
                self.describing = False
                self.after(0, lambda: self.describe_btn.configure(state="normal", text="🔍 Extract Prompt"))

        threading.Thread(target=worker, daemon=True).start()

    # ------------------------------------------------------------------
    # Settings + Portable Diagnostics (#10) + Lite Export (#11)
    # ------------------------------------------------------------------
    def _open_settings(self):
        win = tk.Toplevel(self)
        win.title("Settings & Portable Tools")
        win.geometry("500x395")
        win.configure(bg=BG)
        win.transient(self)
        frm = tk.Frame(win, bg=PANEL, padx=14, pady=14, highlightbackground=BORDER, highlightthickness=1)
        frm.pack(fill="both", expand=True, padx=12, pady=12)

        tk.Label(frm, text="Prompt Extractor Mode:", font=("Segoe UI", 9, "bold"), fg=TEXT, bg=PANEL).pack(anchor="w")
        ttk.Combobox(frm, textvariable=self.extractor_mode, values=["auto", "api", "local"], width=12, state="readonly").pack(anchor="w", pady=(2, 6))
        tk.Label(frm, text="Vision API Base URL:", font=("Segoe UI", 9, "bold"), fg=TEXT, bg=PANEL).pack(anchor="w")
        v_var = tk.StringVar(value=self.vision_base)
        tk.Entry(frm, textvariable=v_var, bg=PANEL_ALT, fg=TEXT, insertbackground=TEXT, relief="flat").pack(fill="x", pady=(2, 8))
        tk.Label(frm, text="ComfyUI Backend Port:", font=("Segoe UI", 9, "bold"), fg=TEXT, bg=PANEL).pack(anchor="w")
        p_var = tk.StringVar(value=self.port)
        tk.Entry(frm, textvariable=p_var, width=10, bg=PANEL_ALT, fg=TEXT, insertbackground=TEXT, relief="flat").pack(anchor="w", pady=(2, 8))

        ttk.Checkbutton(frm, text="Include prompt slug + timestamp in output filenames", variable=self.slug_naming_var).pack(anchor="w")
        ttk.Checkbutton(frm, text="Auto-clean temporary input/studio_ref_* files on exit", variable=self.auto_clean_var).pack(anchor="w", pady=(2, 12))

        tools = tk.Frame(frm, bg=PANEL)
        tools.pack(fill="x", pady=(4, 12))
        self._btn(tools, "🩺 Portable Diagnostics", PANEL_ALT, ACCENT, self._show_diagnostics, padx=10, pady=5, font_size=8).pack(side="left", padx=(0, 6))
        self._btn(tools, "📤 Export Lite Copy", PANEL_ALT, ACCENT_PURPLE, self._export_lite, padx=10, pady=5, font_size=8).pack(side="left", padx=(0, 6))
        self._btn(tools, "▶ Run QA Check", PANEL_ALT, GREEN_DARK, self._run_qa_dialog, padx=10, pady=5, font_size=8).pack(side="left")

        def save():
            self.vision_base = v_var.get().strip().rstrip("/") or "http://127.0.0.1:8080/v1"
            new_port = p_var.get().strip() or "8188"
            changed = new_port != self.port
            self.port = new_port
            self._save_config()
            if changed:
                self._start_ws()
            win.destroy()

        tk.Button(frm, text="Save Settings", command=save, bg=ACCENT, fg="#fff", relief="flat", padx=12, pady=6, cursor="hand2").pack(anchor="e")

    def _show_diagnostics(self):
        parts = [f"Root: {ROOT_DIR}", ""]
        for name in ("engine", "models", "output", "cache", "logs"):
            sz = folder_size_bytes(ROOT_DIR / name)
            parts.append(f"{name:10s}: {format_gb(sz)}")
        gpu = get_gpu_usage()
        parts.append("")
        parts.append(f"GPU: {gpu[4]} ({gpu[1]} MiB, driver {gpu[5]})" if gpu else "GPU: Not detected")
        cfg = COMFY_DIR / ".venv" / "pyvenv.cfg"
        parts.append(f"pyvenv.cfg: {'OK' if cfg.exists() and str(ROOT_DIR).lower() in cfg.read_text(encoding='utf-8', errors='replace').lower() else 'Will auto-fix on Start.bat'}")
        messagebox.showinfo("Portable Diagnostics", "\n".join(parts))

    def _export_lite(self):
        dest = filedialog.askdirectory(title="Select destination folder for Lite Portable Copy (no models/output)")
        if not dest:
            return
        target = Path(dest) / "Qwen-Image-Studio-Lite"
        if target.exists():
            messagebox.showwarning("Exists", f"Folder already exists:\n{target}")
            return
        self.gen_status_var.set(f"Exporting Lite copy to {target}...")

        def worker():
            try:
                target.mkdir(parents=True, exist_ok=True)
                shutil.copy2(ROOT_DIR / "Start.bat", target / "Start.bat")
                if (ROOT_DIR / "README.md").exists():
                    shutil.copy2(ROOT_DIR / "README.md", target / "README.md")
                shutil.copytree(APP_DIR, target / "app", ignore=shutil.ignore_patterns("__pycache__", "config.json", "history.json"))
                subprocess.run(["robocopy", str(ENGINE_DIR), str(target / "engine"), "/E", "/MT:8", "/NFL", "/NDL", "/NJH", "/NJS", "/NP", "/XD", "__pycache__", "output", "temp"], creationflags=CREATE_NO_WINDOW)
                for sub in ("models/diffusion_models", "models/text_encoders", "models/vae", "models/loras", "input", "output", "logs", "cache"):
                    (target / sub).mkdir(parents=True, exist_ok=True)
                self.after(0, lambda: (self.gen_status_var.set(f"Lite export complete: {target}"), messagebox.showinfo("Export Complete", f"Lite portable copy ready at:\n{target}\n\nMove to a USB drive and use 'Models' to download models on the target PC.")))
            except Exception as exc:
                self.after(0, lambda e=exc: messagebox.showerror("Export Error", str(e)))

        threading.Thread(target=worker, daemon=True).start()

    def _run_qa_dialog(self):
        self.gen_status_var.set("Running automated QA check...")

        def worker():
            py = ROOT_DIR / "engine" / "python" / "python.exe"
            proc = subprocess.run([str(py), str(APP_DIR / "qa_check.py")], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, creationflags=CREATE_NO_WINDOW)
            self.after(0, lambda out=proc.stdout: messagebox.showinfo("QA Check Results", out[-1800:]))

        threading.Thread(target=worker, daemon=True).start()

    def refresh_model_dropdowns(self):
        unets = list_local_files("diffusion_models")
        clips = list_local_files("text_encoders")
        vaes = list_local_files("vae")
        loras = list_local_files("loras")
        self.unet_cb.configure(values=unets if unets else ["(No models - open Models)"])
        self.clip_cb.configure(values=clips if clips else ["(No encoders - open Models)"])
        if unets and self.unet_var.get() not in unets:
            self.unet_var.set(DEFAULT_UNET if DEFAULT_UNET in unets else unets[0])
        if clips and self.clip_var.get() not in clips:
            self.clip_var.set(DEFAULT_CLIP if DEFAULT_CLIP in clips else clips[0])
        if vaes and self.vae_var.get() not in vaes:
            self.vae_var.set(DEFAULT_VAE if DEFAULT_VAE in vaes else vaes[0])
        if loras and self.lora_var.get() not in loras:
            self.lora_var.set(DEFAULT_LORA_8 if DEFAULT_LORA_8 in loras else loras[0])

    def _pick_output_dir(self):
        chosen = filedialog.askdirectory(title="Select Output Folder", initialdir=str(self.output_dir))
        if chosen:
            self.output_dir = Path(chosen)
            self.output_dir.mkdir(parents=True, exist_ok=True)
            self.output_dir_var.set(str(self.output_dir))
            self._save_config()
            self._refresh_gallery()

    def _on_mode_change(self):
        mode = self.mode_var.get()
        if mode == "turbo8":
            self.steps_var.set("8"); self.cfg_var.set("1.0"); self.lora_var.set(DEFAULT_LORA_8)
        elif mode == "turbo4":
            self.steps_var.set("4"); self.cfg_var.set("1.0"); self.lora_var.set(DEFAULT_LORA_4)
        else:
            self.steps_var.set("35"); self.cfg_var.set("5.0")

    def _open_output(self):
        self.output_dir.mkdir(parents=True, exist_ok=True)
        os.startfile(str(self.output_dir))

    def _open_last_image(self):
        if self.last_output_path and self.last_output_path.exists():
            os.startfile(str(self.last_output_path))
        else:
            self._open_output()

    # ------------------------------------------------------------------
    # Telemetry + Backend PID Management (#8, #13)
    # ------------------------------------------------------------------
    def _start_monitor(self):
        def loop():
            while not self.stop_event.is_set():
                up = is_up(f"{self.comfy_url}/system_stats")
                self.after(0, lambda u=up: (self.dot.itemconfig(self._dot_id, fill=GREEN if u else RED), self.status_var.set("ComfyUI: ONLINE" if u else "ComfyUI: OFFLINE")))
                v_up = is_up(f"{self.vision_base}/models")
                self.after(0, lambda v=v_up: self.vision_status_var.set("Vision API: READY" if v else "Vision API: offline (local ready)"))
                ram = get_ram_usage()
                if ram:
                    self.after(0, lambda u=ram[0], t=ram[1], pc=ram[2]: self.ram_var.set(f"RAM: {u:.1f}/{t:.0f} GB ({pc}%)"))
                gpu = get_gpu_usage()
                if gpu:
                    self.after(0, lambda u=gpu[0], t=gpu[1]: self.vram_var.set(f"VRAM: {u}/{t} MiB"))
                    self.after(0, lambda ut=gpu[2], tp=gpu[3]: self.gpu_var.set(f"GPU: {ut}% {tp}°C"))
                time.sleep(2.5)

        threading.Thread(target=loop, daemon=True).start()

    def _start_backend(self):
        if is_up(f"{self.comfy_url}/system_stats"):
            self.gen_status_var.set("ComfyUI backend is already running.")
            return
        if not COMFY_PY.exists() or not (COMFY_DIR / "main.py").exists():
            messagebox.showerror("Missing Engine", f"Bundled ComfyUI not found at:\n{COMFY_DIR}")
            return
        ensure_dirs()
        write_extra_model_paths()
        self.output_dir.mkdir(parents=True, exist_ok=True)
        env = os.environ.copy()
        env["HF_HOME"] = str(CACHE_DIR / "hf")
        env["HUGGINGFACE_HUB_CACHE"] = str(CACHE_DIR / "hf" / "hub")
        env["TORCH_HOME"] = str(CACHE_DIR / "torch")
        env["XDG_CACHE_HOME"] = str(CACHE_DIR / "xdg")

        cmd = [
            str(COMFY_PY), "main.py", "--listen", "127.0.0.1", "--port", str(self.port),
            "--extra-model-paths-config", str(EXTRA_PATHS_FILE),
            "--user-directory", str(COMFY_USER_DIR),
            "--input-directory", str(INPUT_DIR),
            "--output-directory", str(self.output_dir),
        ]
        self.gen_status_var.set("Starting portable ComfyUI backend (~20s)...")
        try:
            log_file = open(BACKEND_LOG, "w", encoding="utf-8", errors="replace")
            self.backend_proc = subprocess.Popen(cmd, cwd=str(COMFY_DIR), env=env, stdout=log_file, stderr=subprocess.STDOUT, creationflags=CREATE_NO_WINDOW)
            BACKEND_PID_FILE.write_text(str(self.backend_proc.pid), encoding="utf-8")
        except Exception as exc:
            self.gen_status_var.set(f"Startup error: {exc}")

    def _stop_backend(self):
        killed = False
        if self.backend_proc and self.backend_proc.poll() is None:
            kill_pid(self.backend_proc.pid)
            self.backend_proc = None
            killed = True
        if BACKEND_PID_FILE.exists():
            try:
                pid = int(BACKEND_PID_FILE.read_text(encoding="utf-8").strip())
                kill_pid(pid)
                killed = True
            except Exception:
                pass
            BACKEND_PID_FILE.unlink(missing_ok=True)
        self.gen_status_var.set("Backend stopped." if killed else "No owned backend process running.")

    # ------------------------------------------------------------------
    # Generation (#4 WS, #6 Start & Generate, #14 Pre-flight checks)
    # ------------------------------------------------------------------
    def _build_workflow_api(self, prompt_text, neg_text, width, height, steps, cfg, denoise, seed, ref_filenames, prefix, ref_res):
        use_turbo = self.mode_var.get() in ("turbo8", "turbo4")
        nodes = {
            "1": {"class_type": "CLIPLoader", "inputs": {"clip_name": self.clip_var.get(), "type": "qwen_image", "device": "default"}},
            "2": {"class_type": "VAELoader", "inputs": {"vae_name": self.vae_var.get()}},
            "3": {"class_type": "UNETLoader", "inputs": {"unet_name": self.unet_var.get(), "weight_dtype": "default"}},
        }
        model_ref = ["3", 0]
        if use_turbo:
            nodes["4"] = {"class_type": "LoraLoaderBypassModelOnly", "inputs": {"model": model_ref, "lora_name": self.lora_var.get(), "strength_model": 1.0}}
            model_ref = ["4", 0]
        nodes["5"] = {"class_type": "QwenImage21Cache", "inputs": {"model": model_ref, "device": "auto", "dtype": "default"}}
        nodes["6"] = {"class_type": "ModelSamplingFlux", "inputs": {"model": ["5", 0], "max_shift": 0.6935483870967742, "base_shift": 0.5, "width": width, "height": height}}

        enc_inputs = {"clip": ["1", 0], "prompt": prompt_text, "negative_prompt": neg_text, "resolution": ref_res}
        latent_ref = ["8", 0]
        if ref_filenames:
            enc_inputs["vae"] = ["2", 0]
            for i, rf in enumerate(ref_filenames, 1):
                nid = str(20 + i)
                nodes[nid] = {"class_type": "LoadImage", "inputs": {"image": rf}}
                enc_inputs[f"images.image_{i}"] = [nid, 0]
            latent_ref = ["7", 2]

        nodes["7"] = {"class_type": "TextEncodeQwenImage21", "inputs": enc_inputs}
        if not ref_filenames:
            nodes["8"] = {"class_type": "EmptyLatentImage", "inputs": {"width": width, "height": height, "batch_size": 1}}
        nodes["9"] = {"class_type": "KSampler", "inputs": {"model": ["6", 0], "positive": ["7", 0], "negative": ["7", 1], "latent_image": latent_ref, "seed": seed, "steps": steps, "cfg": cfg, "sampler_name": "er_sde", "scheduler": "simple", "denoise": denoise}}
        nodes["10"] = {"class_type": "VAEDecode", "inputs": {"samples": ["9", 0], "vae": ["2", 0]}}
        nodes["12"] = {"class_type": "SaveImage", "inputs": {"images": ["10", 0], "filename_prefix": prefix}}
        return nodes

    def _cancel_generation(self):
        self.cancel_gen_event.set()
        self.prog_text_var.set("Cancelling...")
        try:
            http_json(f"{self.comfy_url}/interrupt", {}, timeout=3.0)
        except Exception:
            pass

    def _generate(self):
        if self.generating:
            return
        # Pre-flight model & GPU compatibility checks (#14)
        use_turbo = self.mode_var.get() in ("turbo8", "turbo4")
        warns = check_model_compatibility(self.unet_var.get(), use_turbo, get_gpu_usage())
        if warns and not messagebox.askyesno("Pre-Flight Warning", "\n\n".join(warns) + "\n\nContinue anyway?"):
            return

        # Start & Generate (#6)
        auto_wait = False
        if not is_up(f"{self.comfy_url}/system_stats"):
            if messagebox.askyesno("Backend Offline", "ComfyUI backend is offline.\n\nStart it automatically and generate when ready?"):
                self._start_backend()
                auto_wait = True
            else:
                return

        if not (MODELS_DIR / "diffusion_models" / self.unet_var.get()).exists():
            messagebox.showwarning("Model Missing", "No diffusion model installed yet.\nOpen 'Models' to download one.")
            return
        if use_turbo and not (MODELS_DIR / "loras" / self.lora_var.get()).exists():
            messagebox.showwarning("Turbo LoRA Missing", f"'{self.lora_var.get()}' is not installed.\nOpen 'Models' or switch to Standard 35-step.")
            return

        prompt_text = self.prompt_box.get("1.0", "end").strip()
        if not prompt_text:
            messagebox.showwarning("Prompt Required", "Please enter a prompt.")
            return
        neg_text = self.neg_box.get("1.0", "end").strip()
        try:
            w_str, h_str = self.size_var.get().lower().split("x")
            width, height = round32(int(w_str.strip())), round32(int(h_str.strip()))
            batch = max(1, min(8, int(self.batch_var.get().strip())))
            steps = int(self.steps_var.get().strip())
            cfg = float(self.cfg_var.get().strip())
            denoise = float(self.denoise_var.get())
            ref_res = int(self.ref_res_var.get())
            base_seed = int(self.seed_var.get().strip())
        except ValueError:
            messagebox.showwarning("Invalid Parameters", "Check size (WxH), steps, cfg, and seed.")
            return
        if base_seed < 0:
            base_seed = random.randint(0, 2**32 - 1)

        ref_filenames = []
        for idx, p_str in enumerate(self.ref_images, 1):
            src = Path(p_str)
            if src.exists():
                dst = INPUT_DIR / f"studio_ref_{int(time.time())}_{idx}{src.suffix}"
                shutil.copy2(src, dst)
                ref_filenames.append(dst.name)

        target_out_dir = self.output_dir
        target_out_dir.mkdir(parents=True, exist_ok=True)
        prefix = f"{slugify(prompt_text)}_{time.strftime('%Y%m%d_%H%M%S')}" if self.slug_naming_var.get() else "qwen21-omni"

        self.generating = True
        self.cancel_gen_event.clear()
        self.gen_btn.configure(state="disabled", text="⏳  Generating...")
        self.cancel_btn.configure(state="normal")
        self.prog_bar.configure(value=0)
        self.last_seed = base_seed
        self._record_history(prompt_text, neg_text, base_seed, f"{width}x{height}", steps, cfg)

        def worker():
            try:
                if auto_wait:
                    self.after(0, lambda: self.prog_text_var.set("Waiting for ComfyUI backend to start..."))
                    ready = False
                    for _ in range(45):
                        if self.cancel_gen_event.is_set():
                            return
                        if is_up(f"{self.comfy_url}/system_stats"):
                            ready = True
                            break
                        time.sleep(1.5)
                    if not ready:
                        raise RuntimeError("Timed out waiting for ComfyUI backend to start.")

                t_all = time.perf_counter()
                for b_idx in range(batch):
                    if self.cancel_gen_event.is_set():
                        self.after(0, lambda: self.gen_status_var.set("Generation cancelled."))
                        return
                    cur_seed = base_seed + b_idx
                    self.ws_step_info = None
                    self.step_start_ts = time.perf_counter()
                    wf = self._build_workflow_api(prompt_text, neg_text, width, height, steps, cfg, denoise, cur_seed, ref_filenames, prefix, ref_res)
                    res = http_json(f"{self.comfy_url}/prompt", {"prompt": wf, "client_id": self.client_id}, timeout=30)
                    prompt_id = res["prompt_id"]
                    while True:
                        if self.cancel_gen_event.is_set():
                            return
                        time.sleep(1.0)
                        if self.ws_step_info is None:
                            el = time.perf_counter() - self.step_start_ts
                            self.after(0, lambda bi=b_idx + 1, e=el: self.prog_text_var.set(f"Batch {bi}/{batch} • {e:.1f}s elapsed..."))
                        hist = http_json(f"{self.comfy_url}/history/{prompt_id}", timeout=10)
                        if prompt_id in hist:
                            entry = hist[prompt_id]
                            status = entry.get("status") or {}
                            if status.get("status_str") == "error":
                                raise RuntimeError(f"ComfyUI error: {status}")
                            imgs = ((entry.get("outputs") or {}).get("12") or {}).get("images") or []
                            if imgs:
                                info = imgs[0]
                                data = http_bytes(f"{self.comfy_url}/view?filename={info['filename']}&subfolder={info.get('subfolder','')}&type={info.get('type','output')}")
                                save_path = target_out_dir / info["filename"]
                                if not save_path.exists():
                                    save_path.write_bytes(data)
                                self.last_output_path = save_path
                                self.after(0, lambda b=data, p=save_path: (self._show_image_bytes(b, p), self._refresh_gallery()))
                            break
                total_el = time.perf_counter() - t_all
                self.after(0, lambda te=total_el: (self.prog_bar.configure(value=100), self.prog_text_var.set(f"Done: {batch} image(s) in {te:.1f}s"), self.gen_status_var.set(f"Done in {te:.1f}s • seed={base_seed}")))
            except Exception as exc:
                self.after(0, lambda e=exc: (self.prog_text_var.set("Error"), self.gen_status_var.set(f"Error: {e}")))
            finally:
                self.generating = False
                self.after(0, lambda: (self.gen_btn.configure(state="normal", text="✨  Generate"), self.cancel_btn.configure(state="disabled")))

        threading.Thread(target=worker, daemon=True).start()

    def _show_image_bytes(self, raw_bytes: bytes, path: Path):
        if HAS_PIL:
            img = Image.open(BytesIO(raw_bytes))
            pw = max(320, self.preview_label.winfo_width() - 16)
            ph = max(320, self.preview_label.winfo_height() - 16)
            img.thumbnail((pw, ph), Image.LANCZOS)
            self.preview_photo = ImageTk.PhotoImage(img)
            self.preview_label.configure(image=self.preview_photo, text="")
        else:
            self.preview_label.configure(text=f"Saved:\n{path}")

    def _cleanup_temp_inputs(self):
        if not self.auto_clean_var.get() or not INPUT_DIR.exists():
            return
        for p in INPUT_DIR.glob("studio_ref_*"):
            try:
                p.unlink(missing_ok=True)
            except Exception:
                pass

    def _toggle_style_chip(self, tag: str):
        cur = self.prompt_box.get("1.0", "end").strip()
        if tag.lower() in cur.lower():
            updated = re.sub(rf",?\s*{re.escape(tag)}", "", cur, flags=re.IGNORECASE).strip(" ,")
        else:
            updated = f"{cur}, {tag}" if cur else tag
        self.prompt_box.delete("1.0", "end")
        self.prompt_box.insert("1.0", updated)

    def _enhance_prompt(self):
        raw = self.prompt_box.get("1.0", "end").strip()
        if not raw:
            messagebox.showinfo("Enhance Prompt", "Type a short idea in the Prompt box first.")
            return
        self.enhance_btn.configure(state="disabled", text="⏳...")
        self.gen_status_var.set("Enhancing prompt via Vision/LLM API...")

        def worker():
            try:
                models = http_json(f"{self.vision_base}/models", timeout=3.0).get("data") or []
                model_id = models[0].get("id") if models else "qwen4-35b-a3b-balanced"
                payload = {
                    "model": model_id,
                    "messages": [
                        {"role": "system", "content": "Rewrite the user's short image idea into ONE vivid, detailed, photorealistic English prompt for Qwen-Image 2.1. Keep the user's core subject and intent intact, adding natural lighting, composition, textures, and camera details. Output ONLY the prompt text."},
                        {"role": "user", "content": raw},
                    ],
                    "max_tokens": 250,
                    "temperature": 0.4,
                }
                res = http_json(f"{self.vision_base}/chat/completions", payload, timeout=60.0)
                text = ((res.get("choices") or [{}])[0].get("message", {}).get("content") or "").strip()
                if not text:
                    raise RuntimeError("Empty response.")
                self.after(0, lambda t=text: (self.prompt_box.delete("1.0", "end"), self.prompt_box.insert("1.0", t), self.gen_status_var.set("Prompt enhanced!")))
            except Exception as exc:
                self.after(0, lambda e=exc: (self.gen_status_var.set(f"Enhance failed: {e}"), messagebox.showwarning("Enhance Unavailable", f"Start Strata (or configure Vision API in Settings) to use Magic Enhance.\n\n{e}")))
            finally:
                self.after(0, lambda: self.enhance_btn.configure(state="normal", text="✨ Enhance"))

        threading.Thread(target=worker, daemon=True).start()

    def _restore_last_session(self):
        sess = self.config_data.get("last_session")
        if not isinstance(sess, dict):
            return
        if sess.get("prompt"):
            self.prompt_box.delete("1.0", "end")
            self.prompt_box.insert("1.0", sess["prompt"])
        if sess.get("negative_prompt"):
            self.neg_box.delete("1.0", "end")
            self.neg_box.insert("1.0", sess["negative_prompt"])
        if sess.get("mode"):
            self.mode_var.set(sess["mode"])
        if sess.get("size"):
            self.size_var.set(sess["size"])
        if sess.get("steps"):
            self.steps_var.set(str(sess["steps"]))
        if sess.get("cfg"):
            self.cfg_var.set(str(sess["cfg"]))
        if sess.get("denoise") is not None:
            self.denoise_var.set(float(sess["denoise"]))
            self.denoise_lbl.configure(text=f"{float(sess['denoise']):.2f}")
        if sess.get("ref_res"):
            self.ref_res_var.set(str(sess["ref_res"]))
        for p in sess.get("ref_images") or []:
            if Path(p).exists():
                self._add_ref_image(p)

    def _save_last_session(self):
        self.config_data["last_session"] = {
            "prompt": self.prompt_box.get("1.0", "end").strip(),
            "negative_prompt": self.neg_box.get("1.0", "end").strip(),
            "mode": self.mode_var.get(),
            "size": self.size_var.get(),
            "steps": self.steps_var.get(),
            "cfg": self.cfg_var.get(),
            "denoise": self.denoise_var.get(),
            "ref_res": self.ref_res_var.get(),
            "ref_images": self.ref_images[:4],
        }
        self._save_config()

    def _on_close(self):
        self.stop_event.set()
        try:
            self._save_last_session()
        except Exception:
            pass
        if self.ws_client:
            self.ws_client.stop()
        self._stop_backend()
        self._cleanup_temp_inputs()
        self.destroy()


if __name__ == "__main__":
    app = QwenImageStudio()
    app.mainloop()
