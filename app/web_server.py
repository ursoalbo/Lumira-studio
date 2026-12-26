"""
Lumira Studio — 100% Portable Local HTTP Backend & API Server.
Uses ONLY Python stdlib + existing app modules (hardware, ui_helpers).
Zero external dependencies outside the portable folder.
"""
import base64
import hashlib
import json
import mimetypes
import os
import random
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import uuid
import webbrowser
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.request import Request, urlopen

APP_DIR = Path(__file__).resolve().parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from hardware import check_environment, get_gpu_usage, get_ram_usage
from ui_helpers import MiniWebSocketClient, check_model_compatibility, folder_size_bytes

ROOT_DIR = APP_DIR.parent
WEB_DIR = APP_DIR / "web"
ENGINE_DIR = ROOT_DIR / "engine"
COMFY_DIR = ENGINE_DIR / "ComfyUI"
COMFY_PY = COMFY_DIR / ".venv" / "Scripts" / "python.exe"
COMFY_USER_DIR = ENGINE_DIR / "user"
MODELS_DIR = ROOT_DIR / "models"
LIBRARY_DIR = ROOT_DIR / "library"
LIBRARY_CATS = ("characters", "clothing", "items", "environments")
CAPTION_CACHE = MODELS_DIR / "captioners"
CACHE_DIR = ROOT_DIR / "cache"
INPUT_DIR = ROOT_DIR / "input"
DEFAULT_OUTPUT_DIR = ROOT_DIR / "output"
LOGS_DIR = ROOT_DIR / "logs"
BACKEND_LOG = LOGS_DIR / "backend.log"
BACKEND_PID_FILE = LOGS_DIR / "backend.pid"
EXTRA_PATHS_FILE = ENGINE_DIR / "extra_model_paths.yaml"
CATALOG_FILE = APP_DIR / "models_catalog.json"
CONFIG_FILE = APP_DIR / "config.json"
PRESETS_FILE = APP_DIR / "presets.json"
HISTORY_FILE = APP_DIR / "history.json"
FAVORITES_FILE = APP_DIR / "favorites.json"
CAPTION_HELPER = APP_DIR / "caption_helper.py"

DEFAULT_UNET = "qwen-image-2.1-omni-v0.2-BF16.safetensors"
DEFAULT_CLIP = "qwen3vl_8b_w4a8.safetensors"
DEFAULT_VAE = "qwen_image_2.1_vae_bf16.safetensors"
DEFAULT_LORA_8 = "chatrlabs-omni-turbo-v0.2-8step-fp32.safetensors"
DEFAULT_LORA_4 = "chatrlabs-omni-turbo-v0.2-4step-fp32.safetensors"
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0
UI_PORT = 8788


def ensure_dirs():
    for d in (
        MODELS_DIR / "diffusion_models",
        MODELS_DIR / "text_encoders",
        MODELS_DIR / "vae",
        MODELS_DIR / "loras",
        MODELS_DIR / "upscale_models",
        MODELS_DIR / "unet",
        MODELS_DIR / "checkpoints",
        MODELS_DIR / "clip",
        LIBRARY_DIR / "characters",
        LIBRARY_DIR / "clothing",
        LIBRARY_DIR / "items",
        LIBRARY_DIR / "environments",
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
    base = json.dumps(MODELS_DIR.as_posix())
    content = (
        "portable_models:\n"
        f"  base_path: {base}\n"
        "  diffusion_models: diffusion_models\n"
        "  text_encoders: text_encoders\n"
        "  vae: vae\n"
        "  loras: loras\n"
        "  upscale_models: upscale_models\n"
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


def http_json(url: str, data=None, timeout: float = 5.0):
    if data is not None:
        req = Request(url, data=json.dumps(data).encode("utf-8"), headers={"Content-Type": "application/json"}, method="POST")
    else:
        req = Request(url, headers={"Accept": "application/json"})
    with urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def http_bytes(url: str, timeout: float = 30.0):
    with urlopen(url, timeout=timeout) as resp:
        return resp.read()


def is_up(url: str) -> bool:
    try:
        http_json(url, timeout=1.5)
        return True
    except Exception:
        return False


def slugify(text: str, max_len: int = 32) -> str:
    return re.sub(r"[^a-zA-Z0-9]+", "_", text).strip("_").lower()[:max_len] or "img"


def round32(val: int) -> int:
    return max(256, int(round(val / 32.0)) * 32)


def kill_pid(pid: int):
    if pid <= 0:
        return
    try:
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=CREATE_NO_WINDOW)
    except Exception:
        pass


def resolve_output_dir(saved: str) -> Path:
    if not saved:
        return DEFAULT_OUTPUT_DIR
    p = Path(saved)
    return p if p.is_absolute() else (ROOT_DIR / p).resolve()


def serialize_output_dir(out_dir: Path) -> str:
    try:
        rel = out_dir.resolve().relative_to(ROOT_DIR.resolve())
        return "" if str(rel) == "output" else rel.as_posix()
    except ValueError:
        return str(out_dir)


def list_local_files(category: str) -> list[str]:
    folder = MODELS_DIR / category
    if not folder.exists():
        return []
    return [p.name for p in sorted(folder.iterdir()) if p.is_file() and p.suffix.lower() in (".safetensors", ".gguf", ".ckpt", ".pt", ".pth")]


def extract_comfy_metadata(png_path: Path):
    try:
        from PIL import Image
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


def enhance_prompt_offline(raw: str) -> str:
    """
    100% offline, zero-dependency prompt enhancer tailored for Qwen-Image 2.1.
    Preserves the user's subject and enriches lighting, composition, texture, and camera cues.
    """
    text = raw.strip().rstrip(".")
    low = text.lower()
    additions = []
    if not any(k in low for k in ("photorealistic", "anime", "oil painting", "watercolor", "3d render", "illustration", "sketch", "cyberpunk")):
        additions.append("photorealistic, ultra detailed")
    if not any(k in low for k in ("light", "sun", "glow", "shadow", "golden hour", "neon", "backlit", "overcast")):
        additions.append("soft natural directional lighting with gentle shadow falloff")
    if not any(k in low for k in ("lens", "mm", "close-up", "portrait", "wide shot", "framing", "composition", "depth of field", "bokeh")):
        additions.append("balanced composition, shallow depth of field, natural bokeh")
    if not any(k in low for k in ("texture", "skin", "fabric", "grain", "crisp", "sharp", "detailed")):
        additions.append("rich natural textures, crisp sharp focus, subtle film grain")
    if not additions:
        additions.append("crisp fine detail, harmonious color grading, studio-grade clarity")
    return f"{text}, {', '.join(additions)}."


class StudioState:
    def __init__(self):
        ensure_dirs()
        write_extra_model_paths()
        self.cfg = load_json(CONFIG_FILE, {})
        self.client_id = str(uuid.uuid4())
        self.backend_proc = None
        self.lock = threading.Lock()
        self.gen = {
            "active": False,
            "progress": 0,
            "text": "Ready",
            "batch_idx": 0,
            "batch_total": 1,
            "error": None,
            "last_file": None,
            "last_seed": None,
            "elapsed": 0.0,
            "is_draft": False,
            "draft_items": [],
        }
        self.extract = {
            "active": False,
            "text": "",
        }
        self.cap_proc = None
        self.cap_engine = None
        self.cap_lock = threading.Lock()
        self.cancel_gen = threading.Event()
        self.dl = {
            "active": False,
            "progress": 0,
            "text": "Idle",
            "item_id": None,
            "error": None,
        }
        self.pause_dl = threading.Event()
        self.ws_step = None
        self.ws_start = 0.0
        self.ws = MiniWebSocketClient("127.0.0.1", int(self.cfg.get("comfy_port", 8188)), self.client_id, self._on_ws)
        self.ws.start()

    @property
    def port(self) -> int:
        return int(self.cfg.get("comfy_port", 8188))

    @property
    def comfy_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    @property
    def vision_base(self) -> str:
        return self.cfg.get("vision_api", "http://127.0.0.1:8080/v1").rstrip("/")

    @property
    def output_dir(self) -> Path:
        return resolve_output_dir(self.cfg.get("output_dir", ""))

    def _on_ws(self, msg_type: str, data: dict):
        if msg_type == "progress" and self.gen["active"]:
            val = int(data.get("value", 0))
            mx = max(1, int(data.get("max", 1)))
            pct = (val / mx) * 100.0
            el = max(0.1, time.perf_counter() - self.ws_start) if self.ws_start else 0.0
            eta = (el / max(1, val)) * max(0, mx - val) if val > 0 else 0.0
            self.ws_step = (val, mx)
            b_idx = max(0, self.gen["batch_idx"] - 1)
            b_tot = max(1, self.gen["batch_total"])
            self.gen["progress"] = int(round(((b_idx + pct / 100.0) / b_tot) * 100))
            self.gen["text"] = f"Step {val}/{mx} ({pct:.0f}%) • ETA ~{eta:.0f}s"
        elif msg_type == "executing" and data.get("node") == "10" and self.gen["active"]:
            self.gen["text"] = "Decoding image (VAE)..."

    def start_backend(self):
        if is_up(f"{self.comfy_url}/system_stats"):
            return True, "Already running"
        ensure_dirs()
        write_extra_model_paths()
        out_dir = self.output_dir
        out_dir.mkdir(parents=True, exist_ok=True)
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
            "--output-directory", str(out_dir),
        ]
        log_file = open(BACKEND_LOG, "w", encoding="utf-8", errors="replace")
        self.backend_proc = subprocess.Popen(cmd, cwd=str(COMFY_DIR), env=env, stdout=log_file, stderr=subprocess.STDOUT, creationflags=CREATE_NO_WINDOW)
        BACKEND_PID_FILE.write_text(str(self.backend_proc.pid), encoding="utf-8")
        return True, "Starting ComfyUI backend..."

    def stop_backend(self):
        killed = False
        if self.backend_proc and self.backend_proc.poll() is None:
            kill_pid(self.backend_proc.pid)
            self.backend_proc = None
            killed = True
        if BACKEND_PID_FILE.exists():
            try:
                kill_pid(int(BACKEND_PID_FILE.read_text(encoding="utf-8").strip()))
                killed = True
            except Exception:
                pass
            BACKEND_PID_FILE.unlink(missing_ok=True)
        return True, "Stopped" if killed else "Not running"

    def build_workflow(self, body, seed, ref_filenames, prefix):
        mode = body.get("mode", "turbo8")
        use_turbo = mode in ("turbo8", "turbo4")
        lora_name = body.get("lora") or (DEFAULT_LORA_8 if mode == "turbo8" else DEFAULT_LORA_4)
        width = round32(int(body.get("width", 1024)))
        height = round32(int(body.get("height", 1024)))
        steps = int(body.get("steps", 8 if mode == "turbo8" else (4 if mode == "turbo4" else 35)))
        cfg = float(body.get("cfg", 1.0 if use_turbo else 5.0))
        denoise = float(body.get("denoise", 1.0))
        ref_res = int(body.get("ref_res", 1024))
        unet = body.get("unet") or DEFAULT_UNET
        clip = body.get("clip") or DEFAULT_CLIP
        vae = body.get("vae") or DEFAULT_VAE

        nodes = {
            "1": {"class_type": "CLIPLoader", "inputs": {"clip_name": clip, "type": "qwen_image", "device": "default"}},
            "2": {"class_type": "VAELoader", "inputs": {"vae_name": vae}},
            "3": {"class_type": "UNETLoader", "inputs": {"unet_name": unet, "weight_dtype": "default"}},
        }
        model_ref = ["3", 0]
        if use_turbo:
            nodes["4"] = {"class_type": "LoraLoaderBypassModelOnly", "inputs": {"model": model_ref, "lora_name": lora_name, "strength_model": 1.0}}
            model_ref = ["4", 0]
        nodes["5"] = {"class_type": "QwenImage21Cache", "inputs": {"model": model_ref, "device": "auto", "dtype": "default"}}
        nodes["6"] = {"class_type": "ModelSamplingFlux", "inputs": {"model": ["5", 0], "max_shift": 0.6935483870967742, "base_shift": 0.5, "width": width, "height": height}}

        enc_inputs = {"clip": ["1", 0], "prompt": body.get("prompt", ""), "negative_prompt": body.get("negative_prompt", ""), "resolution": ref_res}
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
        return nodes, width, height, steps, cfg

    def unload_captioner(self):
        with self.cap_lock:
            if self.cap_proc and self.cap_proc.poll() is None:
                try:
                    self.cap_proc.stdin.write("QUIT\n")
                    self.cap_proc.stdin.flush()
                except Exception:
                    pass
                kill_pid(self.cap_proc.pid)
            self.cap_proc = None
            self.cap_engine = None

    def extract_with_warm(self, image_path: Path, engine: str, keep_warm: bool) -> tuple[bool, str]:
        label = "JoyCaption Beta One 4-bit" if engine == "joycaption" else "Florence-2-large"
        self.extract = {"active": True, "text": f"Starting {label}..."}
        try:
            if not keep_warm:
                self.unload_captioner()
                proc = subprocess.Popen(
                    [str(COMFY_PY), str(CAPTION_HELPER), "--image", str(image_path), "--cache-dir", str(CAPTION_CACHE), "--engine", engine],
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", creationflags=CREATE_NO_WINDOW,
                )
                result_text = ""
                for line in proc.stdout:
                    line = line.strip()
                    if line.startswith("STATUS:"):
                        self.extract["text"] = line[7:].strip()
                    elif line.startswith("RESULT:"):
                        result_text = line[7:].strip()
                rc = proc.wait(timeout=600)
                if rc != 0:
                    return False, (proc.stderr.read().strip() if proc.stderr else f"Exit {rc}")[-600:]
                return (True, result_text) if result_text else (False, f"{label} returned empty caption")

            with self.cap_lock:
                if self.cap_proc is None or self.cap_proc.poll() is not None or self.cap_engine != engine:
                    if self.cap_proc and self.cap_proc.poll() is None:
                        kill_pid(self.cap_proc.pid)
                    self.extract["text"] = f"Loading {label} into warm memory..."
                    self.cap_proc = subprocess.Popen(
                        [str(COMFY_PY), str(CAPTION_HELPER), "--serve", "--cache-dir", str(CAPTION_CACHE), "--engine", engine],
                        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", creationflags=CREATE_NO_WINDOW,
                    )
                    self.cap_engine = engine
                    ready = False
                    for line in self.cap_proc.stdout:
                        line = line.strip()
                        if line.startswith("STATUS:"):
                            self.extract["text"] = line[7:].strip()
                        elif line == "READY":
                            ready = True
                            break
                    if not ready:
                        err = self.cap_proc.stderr.read().strip()[-500:] if self.cap_proc.stderr else "Failed to start warm worker"
                        self.cap_proc = None
                        return False, err

                self.extract["text"] = f"Analyzing image with warm {label}..."
                self.cap_proc.stdin.write(json.dumps({"image": str(image_path)}) + "\n")
                self.cap_proc.stdin.flush()
                for line in self.cap_proc.stdout:
                    line = line.strip()
                    if line.startswith("STATUS:"):
                        self.extract["text"] = line[7:].strip()
                    elif line.startswith("RESULT:"):
                        payload = json.loads(line[7:])
                        return (True, payload["prompt"]) if payload.get("ok") else (False, payload.get("error", "Error"))
                return False, "Warm captioner terminated unexpectedly"
        except Exception as exc:
            return False, str(exc)
        finally:
            self.extract = {"active": False, "text": ""}

    def run_upscale(self, filename: str, scale_factor: float = 0.5):
        if self.gen["active"]:
            return False, "Another job is running"
        src = self.output_dir / filename
        if not src.exists():
            return False, "Image not found"
        up_model = MODELS_DIR / "upscale_models" / "RealESRGAN_x4plus.pth"
        if not up_model.exists():
            return False, "Upscaler not installed yet. Download 'RealESRGAN x4plus' in Models."
        self.unload_captioner()
        staged_name = f"studio_up_{int(time.time()*1000)}_{filename}"
        shutil.copy2(src, INPUT_DIR / staged_name)
        self.gen.update({"active": True, "progress": 15, "text": "Upscaling 2×...", "error": None, "is_draft": False, "draft_items": []})

        def worker():
            t0 = time.perf_counter()
            try:
                if not is_up(f"{self.comfy_url}/system_stats"):
                    self.start_backend()
                    for _ in range(45):
                        if is_up(f"{self.comfy_url}/system_stats"):
                            break
                        time.sleep(1.5)
                wf = {
                    "1": {"class_type": "LoadImage", "inputs": {"image": staged_name}},
                    "2": {"class_type": "UpscaleModelLoader", "inputs": {"model_name": "RealESRGAN_x4plus.pth"}},
                    "3": {"class_type": "ImageUpscaleWithModel", "inputs": {"upscale_model": ["2", 0], "image": ["1", 0]}},
                    "4": {"class_type": "ImageScaleBy", "inputs": {"image": ["3", 0], "upscale_method": "lanczos", "scale_by": scale_factor}},
                    "12": {"class_type": "SaveImage", "inputs": {"images": ["4", 0], "filename_prefix": f"up2x_{Path(filename).stem}"}},
                }
                res = http_json(f"{self.comfy_url}/prompt", {"prompt": wf, "client_id": self.client_id}, timeout=30)
                pid = res["prompt_id"]
                while True:
                    time.sleep(0.8)
                    hist = http_json(f"{self.comfy_url}/history/{pid}", timeout=10)
                    if pid in hist:
                        entry = hist[pid]
                        if (entry.get("status") or {}).get("status_str") == "error":
                            raise RuntimeError(str(entry.get("status")))
                        imgs = ((entry.get("outputs") or {}).get("12") or {}).get("images") or []
                        if imgs:
                            info = imgs[0]
                            data = http_bytes(f"{self.comfy_url}/view?filename={urllib.parse.quote(info['filename'])}&subfolder={urllib.parse.quote(info.get('subfolder',''))}&type={info.get('type','output')}")
                            save_path = self.output_dir / info["filename"]
                            if not save_path.exists():
                                save_path.write_bytes(data)
                            self.gen["last_file"] = info["filename"]
                        break
                el = time.perf_counter() - t0
                self.gen["progress"] = 100
                self.gen["text"] = f"Upscaled 2× in {el:.1f}s"
            except Exception as exc:
                self.gen["error"] = str(exc)
                self.gen["text"] = f"Upscale error: {exc}"
            finally:
                self.gen["active"] = False
                (INPUT_DIR / staged_name).unlink(missing_ok=True)

        threading.Thread(target=worker, daemon=True).start()
        return True, "Upscaling started"

    def run_generation(self, body: dict):
        if self.gen["active"]:
            return False, "Generation already running"
        # Always free warm captioner VRAM before ComfyUI generates (#3)
        self.unload_captioner()
        self.cancel_gen.clear()
        batch = max(1, min(8, int(body.get("batch", 1))))
        base_seed = int(body.get("seed", -1))
        if base_seed < 0:
            base_seed = random.randint(0, 2**32 - 1)
        prompt_text = body.get("prompt", "").strip()
        if not prompt_text:
            return False, "Prompt is required"

        ref_filenames = [r for r in (body.get("ref_files") or []) if (INPUT_DIR / r).exists()][:4]
        out_dir = self.output_dir
        out_dir.mkdir(parents=True, exist_ok=True)
        slug_on = self.cfg.get("slug_naming", True)
        prefix = f"{slugify(prompt_text)}_{time.strftime('%Y%m%d_%H%M%S')}" if slug_on else "lumira"

        is_draft = bool(body.get("is_draft", False))
        self.gen.update({
            "active": True, "progress": 0, "text": "Queued...",
            "batch_idx": 0, "batch_total": batch, "error": None,
            "last_seed": base_seed, "is_draft": is_draft, "draft_items": [],
        })

        def worker():
            t_all = time.perf_counter()
            try:
                if not is_up(f"{self.comfy_url}/system_stats"):
                    self.start_backend()
                    self.gen["text"] = "Starting ComfyUI backend (~20s)..."
                    ready = False
                    for _ in range(45):
                        if self.cancel_gen.is_set():
                            return
                        if is_up(f"{self.comfy_url}/system_stats"):
                            ready = True
                            break
                        time.sleep(1.5)
                    if not ready:
                        raise RuntimeError("Timed out waiting for ComfyUI backend.")

                for b_idx in range(batch):
                    if self.cancel_gen.is_set():
                        self.gen["text"] = "Cancelled"
                        return
                    cur_seed = base_seed + b_idx
                    self.gen["batch_idx"] = b_idx + 1
                    self.ws_step = None
                    self.ws_start = time.perf_counter()
                    wf, width, height, steps, cfg = self.build_workflow(body, cur_seed, ref_filenames, prefix)
                    if b_idx == 0:
                        hist_list = load_json(HISTORY_FILE, [])
                        hist_list.insert(0, {"ts": time.strftime("%Y-%m-%d %H:%M"), "prompt": prompt_text, "negative_prompt": body.get("negative_prompt", ""), "seed": base_seed, "size": f"{width}x{height}", "steps": steps, "cfg": cfg})
                        save_json(HISTORY_FILE, hist_list[:25])

                    res = http_json(f"{self.comfy_url}/prompt", {"prompt": wf, "client_id": self.client_id}, timeout=30)
                    prompt_id = res["prompt_id"]
                    while True:
                        if self.cancel_gen.is_set():
                            return
                        time.sleep(0.8)
                        if self.ws_step is None:
                            el = time.perf_counter() - self.ws_start
                            self.gen["text"] = f"Batch {b_idx + 1}/{batch} • {el:.1f}s..."
                        hist = http_json(f"{self.comfy_url}/history/{prompt_id}", timeout=10)
                        if prompt_id in hist:
                            entry = hist[prompt_id]
                            if (entry.get("status") or {}).get("status_str") == "error":
                                raise RuntimeError(str(entry.get("status")))
                            imgs = ((entry.get("outputs") or {}).get("12") or {}).get("images") or []
                            if imgs:
                                info = imgs[0]
                                data = http_bytes(f"{self.comfy_url}/view?filename={urllib.parse.quote(info['filename'])}&subfolder={urllib.parse.quote(info.get('subfolder',''))}&type={info.get('type','output')}")
                                save_path = out_dir / info["filename"]
                                if not save_path.exists():
                                    save_path.write_bytes(data)
                                self.gen["last_file"] = info["filename"]
                                if is_draft:
                                    self.gen["draft_items"].append({"file": info["filename"], "seed": cur_seed})
                            break
                el_all = time.perf_counter() - t_all
                self.gen["progress"] = 100
                self.gen["elapsed"] = round(el_all, 1)
                self.gen["text"] = f"Done in {el_all:.1f}s • seed {base_seed}"
            except Exception as exc:
                self.gen["error"] = str(exc)
                self.gen["text"] = f"Error: {exc}"
            finally:
                self.gen["active"] = False

        threading.Thread(target=worker, daemon=True).start()
        return True, "Started"

    def is_hf_repo_installed(self, repo_id: str, min_mb: int = 200) -> bool:
        folder_name = "models--" + repo_id.replace("/", "--")
        repo_dir = CAPTION_CACHE / "hub" / folder_name
        if not repo_dir.exists():
            return False
        snaps = repo_dir / "snapshots"
        if not snaps.exists():
            return False
        # Check safetensors files (follow symlinks / hardlinks / regular files)
        for sf in snaps.rglob("*.safetensors"):
            try:
                if sf.stat().st_size > 10 * 1024 * 1024:
                    return True
            except OSError:
                pass
        return False

    def get_setup_plan(self) -> dict:
        gpu = get_gpu_usage()
        ram = get_ram_usage()
        free_gb = round(shutil.disk_usage(str(ROOT_DIR)).free / (1024**3), 2)
        vram_gb = round(gpu[1] / 1024.0, 1) if gpu else 0.0
        ram_gb = round(ram[1], 1) if ram else 0.0
        gpu_name = gpu[4] if gpu else "No NVIDIA GPU detected"

        if vram_gb >= 11.5:
            tier = "high"
            tier_label = "Standard / High (BF16 + JoyCaption Beta One 4-bit — best quality & uncensored)"
            rec_ids = {"omni-v0.2-bf16", "qwen3vl-8b-w4a8", "qwen21-vae-bf16", "omni-v0.2-turbo-8step", "joycaption-beta-one-4bit"}
        elif vram_gb >= 7.5:
            tier = "mid"
            tier_label = "Compact (INT8 + JoyCaption Beta One 4-bit)"
            rec_ids = {"omni-v0.2-int8", "qwen3vl-8b-w4a8", "qwen21-vae-bf16", "omni-v0.2-turbo-8step", "joycaption-beta-one-4bit"}
        else:
            tier = "low"
            tier_label = "Minimal (Low VRAM + Florence-2-large)"
            rec_ids = {"omni-v0.2-fp8", "qwen3vl-8b-w4a8", "qwen21-vae-bf16", "omni-v0.2-turbo-8step", "florence-2-large"}

        cat = load_json(CATALOG_FILE, {})
        all_items = []
        for cname in ("diffusion_models", "text_encoders", "vae", "loras", "captioners"):
            for it in (cat.get(cname) or []):
                if it.get("category") == "captioners":
                    installed = self.is_hf_repo_installed(it["filename"])
                else:
                    dest = MODELS_DIR / it["category"] / it["filename"]
                    installed = dest.exists() and dest.stat().st_size > 1024 * 1024
                entry = dict(it)
                entry["installed"] = installed
                entry["recommended"] = it.get("id") in rec_ids
                all_items.append(entry)

        rec_missing_gb = round(sum(float(i.get("size_gb") or 0) for i in all_items if i["recommended"] and not i["installed"]), 2)
        return {
            "system": {"gpu_name": gpu_name, "vram_gb": vram_gb, "ram_gb": ram_gb, "free_disk_gb": free_gb, "tier": tier, "tier_label": tier_label},
            "items": all_items,
            "recommended_missing_gb": rec_missing_gb,
            "all_recommended_installed": rec_missing_gb == 0,
        }

    def start_download(self, items: list[dict]):
        if self.dl["active"]:
            return False, "A download is already running"
        self.pause_dl.clear()
        self.dl.update({"active": True, "progress": 0, "text": "Starting download...", "error": None})

        def worker():
            try:
                for idx, it in enumerate(items, 1):
                    if self.pause_dl.is_set():
                        self.dl["text"] = "Paused"
                        return
                    self.dl["item_id"] = it.get("id", it["filename"])
                    if it.get("category") == "captioners":
                        repo_id = it["filename"]
                        total_bytes_est = float(it.get("size_gb") or 5.5) * (1024**3)
                        hub_dir = CAPTION_CACHE / "hub"
                        hub_dir.mkdir(parents=True, exist_ok=True)
                        blobs_dir = hub_dir / "blobs"
                        base_bytes = sum(p.stat().st_size for p in blobs_dir.rglob("*") if p.is_file()) if blobs_dir.exists() else 0
                        self.dl["text"] = f"[{idx}/{len(items)}] Downloading {it['name']} (~{it.get('size_gb', '?')} GB)..."
                        self.dl["progress"] = 2
                        env = os.environ.copy()
                        env["HF_HOME"] = str(CAPTION_CACHE)
                        env["HUGGINGFACE_HUB_CACHE"] = str(hub_dir)
                        py_code = f"from huggingface_hub import snapshot_download; snapshot_download('{repo_id}', cache_dir=r'{hub_dir}')"
                        proc = subprocess.Popen([str(COMFY_PY), "-c", py_code], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, creationflags=CREATE_NO_WINDOW)
                        t0 = time.perf_counter()
                        while proc.poll() is None:
                            if self.pause_dl.is_set():
                                kill_pid(proc.pid)
                                self.dl["text"] = "Paused (partial download kept in cache)"
                                return
                            time.sleep(1.0)
                            cur_bytes = sum(p.stat().st_size for p in blobs_dir.rglob("*") if p.is_file()) if blobs_dir.exists() else base_bytes
                            got = max(0, cur_bytes - base_bytes)
                            pct = min(98.0, (got / max(1.0, total_bytes_est)) * 100.0)
                            spd = got / max(0.001, time.perf_counter() - t0) / (1024 * 1024)
                            self.dl["progress"] = round(pct, 1)
                            self.dl["text"] = f"[{idx}/{len(items)}] {it['name']} • {got/(1024**3):.2f}/{it.get('size_gb','?')} GB ({pct:.1f}%) • {spd:.1f} MB/s"
                        if proc.returncode != 0:
                            err = proc.stderr.read()[-500:] if proc.stderr else f"Exit {proc.returncode}"
                            raise RuntimeError(err)
                        self.dl["progress"] = round((idx / len(items)) * 100.0, 1)
                        continue
                    dest_dir = MODELS_DIR / it["category"]
                    dest_dir.mkdir(parents=True, exist_ok=True)
                    dest = dest_dir / it["filename"]
                    part = dest.with_suffix(dest.suffix + ".part")
                    if dest.exists() and dest.stat().st_size > 1024 * 1024:
                        continue
                    existing = part.stat().st_size if part.exists() else 0
                    headers = {"User-Agent": "Lumira-Studio-Portable/1.0"}
                    if existing > 0:
                        headers["Range"] = f"bytes={existing}-"
                    req = Request(it["url"], headers=headers)
                    with urlopen(req, timeout=45) as resp:
                        if existing > 0 and getattr(resp, "status", 200) == 200:
                            existing = 0
                        cl = resp.headers.get("Content-Length")
                        total = existing + int(cl) if cl and cl.isdigit() else 0
                        dl = existing
                        t0 = time.perf_counter()
                        with part.open("ab" if existing > 0 else "wb") as f:
                            while True:
                                if self.pause_dl.is_set():
                                    self.dl["text"] = "Paused (partial file kept)"
                                    return
                                chunk = resp.read(1024 * 1024)
                                if not chunk:
                                    break
                                f.write(chunk)
                                dl += len(chunk)
                                spd = (dl - existing) / max(0.001, time.perf_counter() - t0) / (1024 * 1024)
                                pct = (dl / total * 100.0) if total > 0 else 0
                                self.dl["progress"] = round(pct, 1)
                                self.dl["text"] = f"[{idx}/{len(items)}] {it['filename']} • {pct:.1f}% • {spd:.1f} MB/s"
                    os.replace(part, dest)
                self.dl["progress"] = 100
                self.dl["text"] = "All downloads complete!"
            except Exception as exc:
                self.dl["error"] = str(exc)
                self.dl["text"] = f"Error: {exc}"
            finally:
                self.dl["active"] = False
                self.dl["item_id"] = None

        threading.Thread(target=worker, daemon=True).start()
        return True, "Download started"


STATE = StudioState()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        return

    def _send_json(self, obj, code=200):
        raw = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _send_file(self, path: Path, content_type: str | None = None):
        if not path.exists() or not path.is_file():
            self.send_error(404)
            return
        ct = content_type or mimetypes.guess_type(str(path))[0] or "application/octet-stream"
        data = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", ct)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _read_json(self):
        ln = int(self.headers.get("Content-Length", 0))
        if ln <= 0:
            return {}
        return json.loads(self.rfile.read(ln).decode("utf-8"))

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        p = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        if p in ("/", "/index.html"):
            return self._send_file(WEB_DIR / "index.html", "text/html; charset=utf-8")
        if p.startswith("/static/"):
            rel = p[len("/static/"):].replace("..", "")
            return self._send_file(WEB_DIR / rel)
        if p == "/api/status":
            gpu = get_gpu_usage()
            ram = get_ram_usage()
            return self._send_json({
                "comfy_online": is_up(f"{STATE.comfy_url}/system_stats"),
                "comfy_url": STATE.comfy_url,
                "gpu": {"used": gpu[0], "total": gpu[1], "util": gpu[2], "temp": gpu[3], "name": gpu[4], "driver": gpu[5]} if gpu else None,
                "ram": {"used": round(ram[0], 1), "total": round(ram[1], 1), "pct": ram[2]} if ram else None,
                "gen": STATE.gen,
                "extract": STATE.extract,
                "dl": STATE.dl,
                "root_dir": str(ROOT_DIR),
                "output_dir": str(STATE.output_dir),
                "notices": check_environment(ROOT_DIR, MODELS_DIR),
            })
        if p == "/api/config":
            return self._send_json({
                "config": STATE.cfg,
                "output_dir": str(STATE.output_dir),
                "presets": load_json(PRESETS_FILE, {}),
                "history": load_json(HISTORY_FILE, []),
                "local_models": {
                    "diffusion_models": list_local_files("diffusion_models"),
                    "text_encoders": list_local_files("text_encoders"),
                    "vae": list_local_files("vae"),
                    "loras": list_local_files("loras"),
                },
            })
        if p == "/api/setup/plan":
            return self._send_json(STATE.get_setup_plan())
        if p == "/api/models":
            cat = load_json(CATALOG_FILE, {})
            for cname, items in cat.items():
                for it in items:
                    if it.get("category") == "captioners":
                        it["installed"] = STATE.is_hf_repo_installed(it["filename"])
                        it["installed_gb"] = it.get("size_gb", 0) if it["installed"] else 0
                        it["partial_gb"] = 0
                    else:
                        dest = MODELS_DIR / it["category"] / it["filename"]
                        part = dest.with_suffix(dest.suffix + ".part")
                        it["installed"] = dest.exists() and dest.stat().st_size > 1024 * 1024
                        it["installed_gb"] = round(dest.stat().st_size / (1024**3), 2) if it["installed"] else 0
                        it["partial_gb"] = round(part.stat().st_size / (1024**3), 2) if (not it["installed"] and part.exists()) else 0
            return self._send_json({"catalog": cat, "models_dir": str(MODELS_DIR)})
        if p == "/api/library":
            cat_filter = (qs.get("cat", ["all"])[0] or "all").lower()
            q = (qs.get("q", [""])[0] or "").lower()
            cats = LIBRARY_CATS if cat_filter == "all" else ((cat_filter,) if cat_filter in LIBRARY_CATS else LIBRARY_CATS)
            items = []
            for c in cats:
                cdir = LIBRARY_DIR / c
                if not cdir.exists():
                    continue
                for sub in sorted(cdir.iterdir(), key=lambda x: x.stat().st_mtime, reverse=True):
                    meta_p = sub / "meta.json"
                    if sub.is_dir() and meta_p.exists():
                        m = load_json(meta_p, {})
                        if q and q not in (m.get("name", "") + " " + m.get("description", "")).lower():
                            continue
                        m["category"] = c
                        m["id"] = sub.name
                        items.append(m)
            return self._send_json({"items": items, "library_dir": str(LIBRARY_DIR)})
        if p.startswith("/api/library_img/"):
            parts = urllib.parse.unquote(p[len("/api/library_img/"):]).split("/")
            if len(parts) == 3 and parts[0] in LIBRARY_CATS:
                cat, aid, fn = parts[0], parts[1].replace("..", ""), parts[2].replace("..", "")
                return self._send_file(LIBRARY_DIR / cat / aid / fn)
            self.send_error(404)
            return
        if p == "/api/favorites":
            return self._send_json({"favorites": load_json(FAVORITES_FILE, [])})
        if p == "/api/gallery":
            q = (qs.get("q", [""])[0] or "").lower()
            fav_only = (qs.get("fav", ["0"])[0] or "0") == "1"
            favs = set(load_json(FAVORITES_FILE, []))
            out_dir = STATE.output_dir
            files = []
            if out_dir.exists():
                for fp in sorted(out_dir.iterdir(), key=lambda x: x.stat().st_mtime, reverse=True):
                    if fp.is_file() and fp.suffix.lower() in IMAGE_EXTS and (not q or q in fp.name.lower()):
                        is_fav = fp.name in favs
                        if fav_only and not is_fav:
                            continue
                        files.append({"name": fp.name, "size_kb": round(fp.stat().st_size / 1024), "mtime": int(fp.stat().st_mtime), "favorite": is_fav})
            return self._send_json({"files": files[:120], "output_dir": str(out_dir)})
        if p.startswith("/api/image/"):
            fname = urllib.parse.unquote(p[len("/api/image/"):]).replace("..", "").replace("/", "").replace("\\", "")
            return self._send_file(STATE.output_dir / fname)
        if p.startswith("/api/ref/"):
            fname = urllib.parse.unquote(p[len("/api/ref/"):]).replace("..", "").replace("/", "").replace("\\", "")
            return self._send_file(INPUT_DIR / fname)
        if p == "/api/logs":
            if BACKEND_LOG.exists():
                txt = BACKEND_LOG.read_text(encoding="utf-8", errors="replace")
                return self._send_json({"log": txt[-20000:]})
            return self._send_json({"log": "No backend log yet."})
        if p == "/api/diagnostics":
            sizes = {k: round(folder_size_bytes(ROOT_DIR / k) / (1024**3), 2) for k in ("engine", "models", "output", "cache", "logs")}
            cfg = COMFY_DIR / ".venv" / "pyvenv.cfg"
            return self._send_json({
                "root": str(ROOT_DIR),
                "sizes_gb": sizes,
                "pyvenv_ok": cfg.exists() and str(ROOT_DIR).lower() in cfg.read_text(encoding="utf-8", errors="replace").lower(),
            })
        if p == "/api/updates":
            try:
                req = Request("https://huggingface.co/api/models/chatrlabs/Qwen-Image-2.1-Uncensored-Omni-Quantized/tree/main", headers={"User-Agent": "Lumira/1.0"})
                with urlopen(req, timeout=12) as resp:
                    items = json.loads(resp.read().decode("utf-8", errors="replace"))
                dirs = sorted([it["path"] for it in items if it.get("type") == "directory" and it.get("path", "").startswith("omni_v")])
                return self._send_json({"ok": True, "releases": dirs, "latest": dirs[-1] if dirs else "unknown", "current": "omni_v0.2"})
            except Exception as exc:
                return self._send_json({"ok": False, "error": str(exc)})
        self.send_error(404)

    def do_POST(self):
        p = urllib.parse.urlparse(self.path).path
        body = self._read_json()

        if p == "/api/backend/start":
            ok, msg = STATE.start_backend()
            return self._send_json({"ok": ok, "message": msg})
        if p == "/api/backend/stop":
            ok, msg = STATE.stop_backend()
            return self._send_json({"ok": ok, "message": msg})
        if p == "/api/generate":
            ok, msg = STATE.run_generation(body)
            return self._send_json({"ok": ok, "message": msg})
        if p == "/api/generate/cancel":
            STATE.cancel_gen.set()
            try:
                http_json(f"{STATE.comfy_url}/interrupt", {}, timeout=3.0)
            except Exception:
                pass
            return self._send_json({"ok": True})
        if p == "/api/upload_ref":
            data_url = body.get("data_url", "")
            name = re.sub(r"[^a-zA-Z0-9._-]", "_", body.get("name", "ref.png"))
            if "," not in data_url:
                return self._send_json({"ok": False, "error": "Invalid data URL"}, 400)
            raw = base64.b64decode(data_url.split(",", 1)[1])
            fname = f"studio_ref_{int(time.time()*1000)}_{name}"
            fp = INPUT_DIR / fname
            fp.write_bytes(raw)
            meta = extract_comfy_metadata(fp) if fp.suffix.lower() == ".png" else None
            return self._send_json({"ok": True, "filename": fname, "metadata": meta})
        if p == "/api/stage_output_as_ref":
            fname = body.get("name", "").replace("..", "").replace("/", "").replace("\\", "")
            src = STATE.output_dir / fname
            if not src.exists():
                return self._send_json({"ok": False, "error": "Output image not found"}, 404)
            dest_name = f"studio_ref_{int(time.time()*1000)}_{fname}"
            shutil.copy2(src, INPUT_DIR / dest_name)
            return self._send_json({"ok": True, "filename": dest_name})
        if p == "/api/metadata":
            fname = body.get("name", "").replace("..", "").replace("/", "").replace("\\", "")
            meta = extract_comfy_metadata(STATE.output_dir / fname)
            return self._send_json({"ok": bool(meta), "metadata": meta})
        if p == "/api/delete_image":
            fname = body.get("name", "").replace("..", "").replace("/", "").replace("\\", "")
            (STATE.output_dir / fname).unlink(missing_ok=True)
            return self._send_json({"ok": True})
        if p == "/api/gallery/batch_delete":
            names = body.get("names") or []
            removed = 0
            for n in names:
                fn = str(n).replace("..", "").replace("/", "").replace("\\", "")
                fp = STATE.output_dir / fn
                if fp.exists():
                    fp.unlink(missing_ok=True)
                    removed += 1
            return self._send_json({"ok": True, "removed": removed})
        if p == "/api/gallery/batch_favorite":
            names = body.get("names") or []
            favs = load_json(FAVORITES_FILE, [])
            fset = set(favs)
            for n in names:
                if n and n not in fset:
                    favs.append(n)
                    fset.add(n)
            save_json(FAVORITES_FILE, favs)
            return self._send_json({"ok": True, "count": len(names)})
        if p == "/api/extract_prompt":
            ref_name = body.get("ref_file", "")
            fp = INPUT_DIR / ref_name
            if not fp.exists():
                return self._send_json({"ok": False, "error": "Reference image not found"}, 400)
            engine = STATE.cfg.get("captioner_engine", "joycaption")
            keep_warm = bool(STATE.cfg.get("keep_captioner_warm", False))
            label = "JoyCaption Beta One 4-bit" if engine == "joycaption" else "Florence-2-large"
            ok, out = STATE.extract_with_warm(fp, engine, keep_warm)
            if ok:
                return self._send_json({"ok": True, "prompt": out, "source": f"{label}{' (warm)' if keep_warm else ' (offline)'}"})
            return self._send_json({"ok": False, "error": out})
        if p == "/api/upscale":
            ok, msg = STATE.run_upscale(body.get("name", ""), float(body.get("scale", 0.5)))
            return self._send_json({"ok": ok, "message": msg})
        if p == "/api/library/save":
            cat = (body.get("category") or "characters").lower()
            if cat not in LIBRARY_CATS:
                cat = "characters"
            name = (body.get("name") or "").strip()
            if not name:
                return self._send_json({"ok": False, "error": "Name is required"}, 400)
            desc = (body.get("description") or "").strip()
            aid = f"{slugify(name, 28)}_{int(time.time())}"
            adir = LIBRARY_DIR / cat / aid
            adir.mkdir(parents=True, exist_ok=True)
            saved_refs = []
            source = body.get("source", "output")
            if source == "output":
                fn = (body.get("output_file") or "").replace("..", "").replace("/", "").replace("\\", "")
                src = STATE.output_dir / fn
                if src.exists():
                    dst_name = f"ref_1{src.suffix or '.png'}"
                    shutil.copy2(src, adir / dst_name)
                    saved_refs.append(dst_name)
            elif source == "refs":
                for i, fn in enumerate((body.get("ref_files") or [])[:4], 1):
                    clean_fn = str(fn).replace("..", "").replace("/", "").replace("\\", "")
                    src = INPUT_DIR / clean_fn
                    if src.exists():
                        dst_name = f"ref_{i}{src.suffix or '.png'}"
                        shutil.copy2(src, adir / dst_name)
                        saved_refs.append(dst_name)
            elif source == "upload":
                data_url = body.get("data_url", "")
                if "," in data_url:
                    raw = base64.b64decode(data_url.split(",", 1)[1])
                    ext = Path(body.get("filename", "ref.png")).suffix or ".png"
                    dst_name = f"ref_1{ext}"
                    (adir / dst_name).write_bytes(raw)
                    saved_refs.append(dst_name)
            if not saved_refs:
                shutil.rmtree(adir, ignore_errors=True)
                return self._send_json({"ok": False, "error": "No image provided to save"}, 400)
            meta = {"id": aid, "name": name, "category": cat, "description": desc, "refs": saved_refs, "created_at": time.strftime("%Y-%m-%d %H:%M")}
            save_json(adir / "meta.json", meta)
            return self._send_json({"ok": True, "item": meta})
        if p == "/api/library/use":
            cat = (body.get("category") or "").lower()
            aid = (body.get("id") or "").replace("..", "").replace("/", "").replace("\\", "")
            adir = LIBRARY_DIR / cat / aid
            meta_p = adir / "meta.json"
            if cat not in LIBRARY_CATS or not meta_p.exists():
                return self._send_json({"ok": False, "error": "Asset not found"}, 404)
            meta = load_json(meta_p, {})
            staged = []
            for fn in (meta.get("refs") or [])[:4]:
                src = adir / fn
                if src.exists():
                    out_fn = f"studio_ref_{int(time.time()*1000)}_{aid}_{fn}"
                    shutil.copy2(src, INPUT_DIR / out_fn)
                    staged.append({"filename": out_fn, "name": f"{meta.get('name', aid)} ({fn})"})
            return self._send_json({"ok": True, "refs": staged, "description": meta.get("description", ""), "name": meta.get("name", aid), "category": cat})
        if p == "/api/library/update":
            old_cat = (body.get("old_category") or "characters").lower()
            new_cat = (body.get("category") or old_cat).lower()
            if new_cat not in LIBRARY_CATS:
                new_cat = old_cat
            aid = (body.get("id") or "").replace("..", "").replace("/", "").replace("\\", "")
            old_dir = LIBRARY_DIR / old_cat / aid
            meta_p = old_dir / "meta.json"
            if old_cat not in LIBRARY_CATS or not meta_p.exists():
                return self._send_json({"ok": False, "error": "Asset not found"}, 404)
            meta = load_json(meta_p, {})
            meta["name"] = (body.get("name") or meta.get("name", aid)).strip()
            meta["description"] = (body.get("description") or "").strip()
            meta["category"] = new_cat
            target_dir = old_dir
            if new_cat != old_cat:
                target_dir = LIBRARY_DIR / new_cat / aid
                target_dir.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(old_dir), str(target_dir))
            save_json(target_dir / "meta.json", meta)
            return self._send_json({"ok": True, "item": meta})
        if p == "/api/library/describe":
            src_type = body.get("source", "output")
            tmp_fp = None
            target_fp = None
            if src_type == "output":
                fn = (body.get("output_file") or "").replace("..", "").replace("/", "").replace("\\", "")
                target_fp = STATE.output_dir / fn
            elif src_type == "refs":
                rfs = body.get("ref_files") or []
                if rfs:
                    target_fp = INPUT_DIR / str(rfs[0]).replace("..", "").replace("/", "").replace("\\", "")
            elif src_type == "upload":
                data_url = body.get("data_url", "")
                if "," in data_url:
                    raw = base64.b64decode(data_url.split(",", 1)[1])
                    tmp_fp = INPUT_DIR / f"studio_desc_{int(time.time()*1000)}.png"
                    tmp_fp.write_bytes(raw)
                    target_fp = tmp_fp
            if not target_fp or not target_fp.exists():
                return self._send_json({"ok": False, "error": "No image available to describe"}, 400)
            engine = STATE.cfg.get("captioner_engine", "joycaption")
            keep_warm = bool(STATE.cfg.get("keep_captioner_warm", False))
            try:
                ok, out = STATE.extract_with_warm(target_fp, engine, keep_warm)
                return self._send_json({"ok": ok, "description": out if ok else "", "error": "" if ok else out})
            finally:
                if tmp_fp:
                    tmp_fp.unlink(missing_ok=True)
        if p == "/api/library/sheet5":
            cat = (body.get("category") or "characters").lower()
            aid = (body.get("id") or "").replace("..", "").replace("/", "").replace("\\", "")
            adir = LIBRARY_DIR / cat / aid
            meta_p = adir / "meta.json"
            if cat not in LIBRARY_CATS or not meta_p.exists():
                return self._send_json({"ok": False, "error": "Character not found"}, 404)
            if STATE.gen["active"]:
                return self._send_json({"ok": False, "error": "Generation already running"}, 409)
            meta = load_json(meta_p, {})
            if not (meta.get("refs") or []):
                return self._send_json({"ok": False, "error": "No reference image on this character"}, 400)
            src = adir / meta["refs"][0]
            staged_fn = f"studio_ref_sheet_{int(time.time()*1000)}_{src.name}"
            shutil.copy2(src, INPUT_DIR / staged_fn)
            desc = (meta.get("description") or meta.get("name") or "the character").strip()
            angles = [
                ("front_closeup", f"front close-up portrait of {desc}, looking directly at camera, clean studio neutral background, crisp photorealistic lighting"),
                ("three_quarter_left", f"three-quarter left view portrait of {desc}, clean studio neutral background, natural lighting, photorealistic"),
                ("three_quarter_right", f"three-quarter right view portrait of {desc}, clean studio neutral background, natural lighting, photorealistic"),
                ("side_profile", f"side profile view of {desc}, clean studio neutral background, sharp facial contour, natural lighting, photorealistic"),
                ("full_body", f"full-body standing shot of {desc}, head to toe centered in frame, clean studio neutral background, natural lighting, photorealistic"),
            ]
            STATE.unload_captioner()
            STATE.gen.update({"active": True, "progress": 0, "text": "Starting 5-angle Character Sheet...", "batch_idx": 0, "batch_total": 5, "error": None, "is_draft": True, "draft_items": []})
            def sheet_worker():
                t0 = time.perf_counter()
                try:
                    if not is_up(f"{STATE.comfy_url}/system_stats"):
                        STATE.start_backend()
                        for _ in range(45):
                            if is_up(f"{STATE.comfy_url}/system_stats"):
                                break
                            time.sleep(1.5)
                    base_seed = random.randint(0, 2**32 - 1)
                    for idx, (ang_name, ang_prompt) in enumerate(angles, 1):
                        if STATE.cancel_gen.is_set():
                            return
                        STATE.gen["batch_idx"] = idx
                        STATE.gen["text"] = f"Sheet {idx}/5: {ang_name.replace('_', ' ')}..."
                        STATE.gen["progress"] = int(((idx - 1) / 5) * 100)
                        w, h = (768, 1024) if ang_name == "full_body" else (768, 768)
                        body_cfg = {"prompt": ang_prompt, "negative_prompt": "", "mode": "turbo8", "width": w, "height": h, "steps": 8, "cfg": 1.0, "denoise": 0.9, "ref_res": 768}
                        wf, _, _, _, _ = STATE.build_workflow(body_cfg, base_seed + idx, [staged_fn], f"sheet_{slugify(meta.get('name','char'))}_{ang_name}")
                        res = http_json(f"{STATE.comfy_url}/prompt", {"prompt": wf, "client_id": STATE.client_id}, timeout=30)
                        pid = res["prompt_id"]
                        while True:
                            if STATE.cancel_gen.is_set():
                                return
                            time.sleep(0.9)
                            hist = http_json(f"{STATE.comfy_url}/history/{pid}", timeout=10)
                            if pid in hist:
                                entry = hist[pid]
                                if (entry.get("status") or {}).get("status_str") == "error":
                                    raise RuntimeError(str(entry.get("status")))
                                imgs = ((entry.get("outputs") or {}).get("12") or {}).get("images") or []
                                if imgs:
                                    info = imgs[0]
                                    data = http_bytes(f"{STATE.comfy_url}/view?filename={urllib.parse.quote(info['filename'])}&subfolder={urllib.parse.quote(info.get('subfolder',''))}&type={info.get('type','output')}")
                                    (STATE.output_dir / info["filename"]).write_bytes(data)
                                    STATE.gen["last_file"] = info["filename"]
                                    STATE.gen["draft_items"].append({"file": info["filename"], "seed": base_seed + idx, "label": ang_name.replace("_", " ")})
                                break
                    el = time.perf_counter() - t0
                    STATE.gen["progress"] = 100
                    STATE.gen["text"] = f"5-angle Character Sheet complete in {el:.1f}s!"
                except Exception as exc:
                    STATE.gen["error"] = str(exc)
                    STATE.gen["text"] = f"Sheet error: {exc}"
                finally:
                    STATE.gen["active"] = False
                    (INPUT_DIR / staged_fn).unlink(missing_ok=True)
            threading.Thread(target=sheet_worker, daemon=True).start()
            return self._send_json({"ok": True, "message": "Generating 5-angle Character Sheet..."})
        if p == "/api/backup/export":
            bdir = ROOT_DIR / "backups"
            bdir.mkdir(parents=True, exist_ok=True)
            zpath = bdir / f"lumira_backup_{time.strftime('%Y%m%d_%H%M%S')}.zip"
            with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as zf:
                for cfg_f in (CONFIG_FILE, PRESETS_FILE, FAVORITES_FILE, HISTORY_FILE):
                    if cfg_f.exists():
                        zf.write(cfg_f, arcname=f"app/{cfg_f.name}")
                if LIBRARY_DIR.exists():
                    for fp in LIBRARY_DIR.rglob("*"):
                        if fp.is_file():
                            zf.write(fp, arcname=fp.relative_to(ROOT_DIR).as_posix())
            return self._send_json({"ok": True, "path": str(zpath), "size_mb": round(zpath.stat().st_size / (1024**2), 2)})
        if p == "/api/library/delete":
            cat = (body.get("category") or "").lower()
            aid = (body.get("id") or "").replace("..", "").replace("/", "").replace("\\", "")
            if cat in LIBRARY_CATS and aid:
                shutil.rmtree(LIBRARY_DIR / cat / aid, ignore_errors=True)
            return self._send_json({"ok": True})
        if p == "/api/favorites/toggle":
            name = body.get("name", "")
            favs = load_json(FAVORITES_FILE, [])
            if name in favs:
                favs.remove(name)
                is_fav = False
            else:
                favs.append(name)
                is_fav = True
            save_json(FAVORITES_FILE, favs)
            return self._send_json({"ok": True, "favorite": is_fav, "favorites": favs})
        if p == "/api/draft/clean":
            files = body.get("files") or []
            removed = 0
            for fn in files:
                clean_fn = str(fn).replace("..", "").replace("/", "").replace("\\", "")
                fp = STATE.output_dir / clean_fn
                if fp.exists():
                    try:
                        fp.unlink()
                        removed += 1
                    except OSError:
                        pass
            return self._send_json({"ok": True, "removed": removed})
        if p == "/api/mirror":
            try:
                import tkinter as tk
                from tkinter import filedialog
                r = tk.Tk(); r.withdraw(); r.attributes("-topmost", True)
                dest = filedialog.askdirectory(title="Select External Drive / Folder to Mirror Lumira")
                r.destroy()
                if not dest:
                    return self._send_json({"ok": False, "cancelled": True})
                target = str(Path(dest) / "Lumira")
                def run_copy():
                    subprocess.run(["robocopy", str(ROOT_DIR), target, "/E", "/MT:8", "/XO", "/NFL", "/NDL", "/NJH", "/NJS", "/NP"], creationflags=CREATE_NO_WINDOW)
                threading.Thread(target=run_copy, daemon=True).start()
                return self._send_json({"ok": True, "target": target})
            except Exception as exc:
                return self._send_json({"ok": False, "error": str(exc)})
        if p == "/api/enhance":
            raw = body.get("prompt", "").strip()
            if not raw:
                return self._send_json({"ok": False, "error": "Enter a short prompt first"})
            enhanced = enhance_prompt_offline(raw)
            return self._send_json({"ok": True, "prompt": enhanced, "source": "offline"})
        if p == "/api/config":
            new_cfg = body.get("config") or {}
            STATE.cfg.update(new_cfg)
            save_json(CONFIG_FILE, STATE.cfg)
            return self._send_json({"ok": True})
        if p == "/api/presets/save":
            presets = load_json(PRESETS_FILE, {})
            name = (body.get("name") or "").strip()
            if name:
                presets[name] = body.get("data") or {}
                save_json(PRESETS_FILE, presets)
            return self._send_json({"ok": True, "presets": presets})
        if p == "/api/presets/delete":
            presets = load_json(PRESETS_FILE, {})
            presets.pop(body.get("name", ""), None)
            save_json(PRESETS_FILE, presets)
            return self._send_json({"ok": True, "presets": presets})
        if p == "/api/setup/run":
            ids = set(body.get("ids") or [])
            plan = STATE.get_setup_plan()
            to_dl = [it for it in plan["items"] if (not it["installed"]) and (it.get("id") in ids)]
            if not to_dl:
                return self._send_json({"ok": True, "nothing_to_do": True, "message": "Everything selected is already installed!"})
            ok, msg = STATE.start_download(to_dl)
            return self._send_json({"ok": ok, "count": len(to_dl), "message": msg})
        if p == "/api/models/download":
            items = body.get("items") or []
            ok, msg = STATE.start_download(items)
            return self._send_json({"ok": ok, "message": msg})
        if p == "/api/models/pause":
            STATE.pause_dl.set()
            return self._send_json({"ok": True})
        if p == "/api/models/delete":
            dest = MODELS_DIR / body.get("category", "") / body.get("filename", "")
            dest.unlink(missing_ok=True)
            return self._send_json({"ok": True})
        if p == "/api/open_folder":
            which = body.get("which", "output")
            target = STATE.output_dir if which == "output" else (MODELS_DIR if which == "models" else LOGS_DIR)
            target.mkdir(parents=True, exist_ok=True)
            os.startfile(str(target))
            return self._send_json({"ok": True})
        if p == "/api/pick_output_dir":
            try:
                import tkinter as tk
                from tkinter import filedialog
                r = tk.Tk()
                r.withdraw()
                r.attributes("-topmost", True)
                chosen = filedialog.askdirectory(title="Select Output Folder", initialdir=str(STATE.output_dir))
                r.destroy()
                if chosen:
                    out_p = Path(chosen)
                    out_p.mkdir(parents=True, exist_ok=True)
                    STATE.cfg["output_dir"] = serialize_output_dir(out_p)
                    save_json(CONFIG_FILE, STATE.cfg)
                    return self._send_json({"ok": True, "output_dir": str(out_p)})
                return self._send_json({"ok": False, "cancelled": True})
            except Exception as exc:
                return self._send_json({"ok": False, "error": str(exc)})
        if p == "/api/cache/clear":
            removed = 0
            for fp in list(INPUT_DIR.glob("studio_ref_*")):
                try:
                    fp.unlink(missing_ok=True)
                    removed += 1
                except Exception:
                    pass
            if CACHE_DIR.exists():
                for sub in ("hf", "torch", "pip", "xdg"):
                    d = CACHE_DIR / sub
                    if d.exists():
                        shutil.rmtree(d, ignore_errors=True)
                        d.mkdir(parents=True, exist_ok=True)
                        removed += 1
            return self._send_json({"ok": True, "removed": removed})
        if p == "/api/shutdown":
            def do_exit():
                time.sleep(0.4)
                STATE.ws.stop()
                STATE.unload_captioner()
                STATE.stop_backend()
                if STATE.cfg.get("auto_clean_inputs", True):
                    for fp in INPUT_DIR.glob("studio_ref_*"):
                        try:
                            fp.unlink(missing_ok=True)
                        except Exception:
                            pass
                os._exit(0)
            threading.Thread(target=do_exit, daemon=True).start()
            return self._send_json({"ok": True})
        self.send_error(404)


def open_app_window(url: str):
    edge_paths = [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ]
    for ep in edge_paths:
        if os.path.exists(ep):
            subprocess.Popen([ep, f"--app={url}", "--window-size=1440,900"])
            return
    webbrowser.open(url)


def bind_server(start_port: int = UI_PORT):
    for port in range(start_port, start_port + 20):
        try:
            srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
            return srv, port
        except OSError:
            continue
    raise RuntimeError(f"Could not bind any port in range {start_port}..{start_port + 19}")


def main():
    no_open = "--no-open" in sys.argv
    srv, port = bind_server(UI_PORT)
    url = f"http://127.0.0.1:{port}"
    if not no_open:
        threading.Timer(0.5, lambda: open_app_window(url)).start()
    print(f"Lumira running at {url}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        STATE.ws.stop()
        STATE.stop_backend()


if __name__ == "__main__":
    main()
