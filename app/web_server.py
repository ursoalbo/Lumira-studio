"""
Lumira Studio — 100% Portable Local HTTP Backend & API Server.
Uses ONLY Python stdlib + existing app modules.
Zero external dependencies outside the portable folder.
"""
import base64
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
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.request import Request, urlopen

APP_DIR = Path(__file__).resolve().parent
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

import engine_setup
import model_scan
import platform_support as plat
from core_helpers import MiniWebSocketClient, folder_size_bytes
from hardware import (
    amd_discrete_index,
    amd_hsa_override,
    check_environment,
    get_gpu_usage,
    get_ram_usage,
    gpu_problem,
    gpu_vendor,
    linux_gpu_group_warning,
    recommended_engine_key,
)

ROOT_DIR = plat.find_root(APP_DIR)
WEB_DIR = APP_DIR / "web"
ENGINE_DIR = ROOT_DIR / "engine"
COMFY_DIR = ENGINE_DIR / "ComfyUI"
COMFY_PY = plat.engine_python(ROOT_DIR)
COMFY_RUNNER = APP_DIR / "comfy_runner.py"
COMFY_USER_DIR = ENGINE_DIR / "user"
MODELS_DIR = ROOT_DIR / "models"
LIBRARY_DIR = ROOT_DIR / "library"
LIBRARY_CATS = ("characters", "scenes", "clothing", "items", "environments")
CAPTION_CACHE = MODELS_DIR / "captioners"
CACHE_DIR = ROOT_DIR / "cache"
INPUT_DIR = ROOT_DIR / "input"
DEFAULT_OUTPUT_DIR = ROOT_DIR / "output"
LOGS_DIR = ROOT_DIR / "logs"
BACKEND_LOG = LOGS_DIR / "backend.log"
URL_FILE = LOGS_DIR / f"{plat.platform_key()}.url"
EXTRA_PATHS_FILE = ENGINE_DIR / "extra_model_paths.yaml"
CATALOG_FILE = APP_DIR / "models_catalog.json"
SETTINGS_DIR = ROOT_DIR / "settings"
CONFIG_FILE = SETTINGS_DIR / "config.json"
PRESETS_FILE = SETTINGS_DIR / "presets.json"
HISTORY_FILE = SETTINGS_DIR / "history.json"
FAVORITES_FILE = SETTINGS_DIR / "favorites.json"
CAPTION_HELPER = APP_DIR / "caption_helper.py"

DEFAULT_UNET = "qwen-image-2.1-omni-v0.2-BF16.safetensors"
DEFAULT_CLIP = "qwen3vl_8b_w4a8.safetensors"
DEFAULT_VAE = "qwen_image_2.1_vae_bf16.safetensors"
DEFAULT_LORA_8 = "chatrlabs-omni-turbo-v0.2-8step-fp32.safetensors"
DEFAULT_LORA_4 = "chatrlabs-omni-turbo-v0.2-4step-fp32.safetensors"
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
MODEL_CATS = ("diffusion_models", "text_encoders", "vae", "loras", "upscale_models", "unet", "checkpoints", "clip")
UI_PORT = 8788
# For tests on machines without a graphics card: LUMIRA_COMFY_ARGS=--cpu
EXTRA_COMFY_ARGS = os.environ.get("LUMIRA_COMFY_ARGS", "").split()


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
        SETTINGS_DIR,
    ):
        d.mkdir(parents=True, exist_ok=True)
    # Settings used to live next to the code, where an update could overwrite them.
    for f in (CONFIG_FILE, PRESETS_FILE, HISTORY_FILE, FAVORITES_FILE):
        old = APP_DIR / f.name
        if old.exists() and not f.exists():
            shutil.move(str(old), str(f))


def write_extra_model_paths(in_place: dict):
    """Lumira's own models first, then the folders of models used from this computer."""
    def section(name, base, cats):
        lines = [f"{name}:", f"  base_path: {json.dumps(Path(base).as_posix(), ensure_ascii=False)}"]
        return "\n".join(lines + [f"  {c}: {d}" for c, d in cats]) + "\n"

    content = section("portable_models", MODELS_DIR, [(c, c) for c in MODEL_CATS])
    for i, (key, path) in enumerate(sorted(in_place.items())):
        content += section(f"this_computer_{i}", Path(path).parent, [(key.split("/", 1)[0], ".")])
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
    # Write next to the file, then swap: a stick pulled out mid-write keeps the old settings.
    part = path.with_name(path.name + ".tmp")
    part.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(part, path)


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


def comfy_error(status: dict) -> str:
    """The one line worth showing out of ComfyUI's long error report."""
    text = next((d.get("exception_message", "") for kind, d in status.get("messages") or [] if kind == "execution_error"), "").strip()
    if "VRAM" in text or "out of memory" in text.lower():
        return f"Not enough free video memory. Close other apps that use the graphics card and try again. ({text})"
    return text or "ComfyUI could not finish this image. Open Logs to see why."


def slugify(text: str, max_len: int = 32) -> str:
    return re.sub(r"[^a-zA-Z0-9]+", "_", text).strip("_").lower()[:max_len] or "img"


def round32(val: int) -> int:
    return max(256, int(round(val / 32.0)) * 32)


def plain_name(name) -> str:
    """The name if it is a bare file or folder name, '' if it could point anywhere else."""
    name = str(name or "")
    bad = name in ("", ".", "..") or any(c in name for c in "/\\:\0")
    return "" if bad else name


def inside(base: Path, *names) -> Path | None:
    """base/names, or None if any of them is not a plain name."""
    clean = [plain_name(n) for n in names]
    return base.joinpath(*clean) if all(clean) else None


def hf_repo_dir(repo_id: str) -> Path:
    """Where huggingface_hub keeps this model inside the Lumira folder."""
    return CAPTION_CACHE / "hub" / ("models--" + repo_id.replace("/", "--"))


def downloaded_bytes(repo: Path) -> int:
    """
    Bytes of this model on the drive so far. A file starts in blobs/ and moves to snapshots/ when it is
    done, so both count, and a file may move away between listing it and reading its size.
    """
    total = 0
    for base, _, files in os.walk(repo):
        for name in files:
            path = os.path.join(base, name)
            try:
                if not os.path.islink(path):
                    total += os.stat(path).st_size
            except OSError:
                pass
    return total


def drop_unfinished(repo: Path):
    """huggingface_hub never continues an unfinished file; left alone, it would fill up the drive."""
    for part in repo.glob("blobs/*.incomplete"):
        for _ in range(10):
            try:
                part.unlink(missing_ok=True)
                break
            except OSError:
                time.sleep(0.3)  # Windows can hold on to a file for a moment after its program ended


def free_port(start: int) -> int:
    """First free port, so Lumira never talks to another ComfyUI already running here."""
    for port in range(start, start + 100):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            if os.name != "nt":
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                probe.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    raise RuntimeError(f"No free port between {start} and {start + 99}")


def resolve_output_dir(saved: str) -> Path:
    # "D:\\Pictures" means nothing on Linux or macOS, so it falls back to the normal folder there.
    if not saved or (os.name != "nt" and ("\\" in saved or saved[1:2] == ":")):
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
    return [p.name for p in sorted(folder.iterdir()) if p.is_file() and not p.name.startswith("._") and p.suffix.lower() in (".safetensors", ".gguf", ".ckpt", ".pt", ".pth")]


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
        self.cfg = load_json(CONFIG_FILE, {})
        if not self.cfg.get("captioner_engine"):
            self.cfg["captioner_engine"] = "florence" if gpu_vendor() in ("amd", "intel", "apple") else "joycaption"
        self.machine = plat.load_machine_settings(ROOT_DIR)
        old_out = self.cfg.pop("output_dir", "")
        if old_out:
            self.set_output_dir(old_out)
            save_json(CONFIG_FILE, self.cfg)
        self.port = int(self.cfg.get("comfy_port", 8188))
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
        self.sheet_jobs = {}
        self.desc_queue = []
        self.desc_lock = threading.Lock()
        self.desc_current = ""
        self.desc_thread = None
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
        self.scan = {"active": False, "text": "", "results": [], "error": None, "done": False}
        self.stop_scan = threading.Event()
        self.copy = {"active": False, "progress": 0, "text": "", "error": None}
        self.stop_copy = threading.Event()
        self.closing_at = 0.0
        self.window = None
        self.quitting = False
        self.ws_step = None
        self.ws_start = 0.0
        self.ws = None

    def engine_ready(self) -> bool:
        """True for our own engine (CUDA/ROCm/XPU/MPS), and for one made by the older Install.bat."""
        old = COMFY_DIR / ".venv" / "Scripts" / "python.exe"
        rec_key = recommended_engine_key()
        return (
            engine_setup.is_installed(ROOT_DIR, rec_key)
            or engine_setup.is_installed(ROOT_DIR, plat.platform_key())
            or (COMFY_PY == old and old.exists())
        )

    def install_engines(self, systems: list[str], then=None):
        """Installs engines in the background, reporting through the download bar."""
        if self.dl["active"]:
            return False, "A download is already running"
        # ComfyUI is shared, so replacing it for another system would break an engine from the old Install.bat.
        rec_key = recommended_engine_key()
        if not engine_setup.comfy_ready(ROOT_DIR) and rec_key not in systems:
            systems = [rec_key, *systems]
        self.stop_backend()  # Windows cannot replace files that are in use
        self.pause_dl.clear()
        self.dl.update({"active": True, "progress": 0, "text": "Preparing the engine...", "error": None})

        def worker():
            done = False
            try:
                for i, key in enumerate(systems, 1):
                    label = engine_setup.SYSTEMS[key]["label"]
                    prefix = f"{label} engine: " if len(systems) == 1 else f"{label} engine ({i} of {len(systems)}): "

                    def say(text, pct=None):
                        self.dl["text"] = prefix + text
                        if pct is not None:
                            self.dl["progress"] = min(99, round(pct, 1))

                    engine_setup.install(ROOT_DIR, key, say, self.pause_dl.is_set)
                global COMFY_PY
                COMFY_PY = plat.engine_python(ROOT_DIR)
                self.dl.update(progress=100, text="The engine is ready.")
                done = True
            except engine_setup.Cancelled:
                self.dl["text"] = "Engine setup paused. Click Setup to continue."
            except Exception as exc:
                self.dl.update(error=str(exc), text=f"Error: {exc}")
            finally:
                self.dl["active"] = False
            if done and then:
                then()

        threading.Thread(target=worker, daemon=True).start()
        return True, "Engine setup started"

    def backend_up(self) -> bool:
        """Only our own ComfyUI counts, never another one on this computer."""
        proc = self.backend_proc
        return bool(proc and proc.poll() is None and is_up(f"{self.comfy_url}/system_stats"))

    def wait_backend(self, cancelled=lambda: False) -> bool:
        """Starts ComfyUI if needed and waits. The first start from a USB stick can take minutes."""
        if self.backend_up():
            return True
        self.start_backend()
        deadline = time.monotonic() + 600
        while time.monotonic() < deadline and not cancelled():
            if self.backend_up():
                return True
            if self.backend_proc is None or self.backend_proc.poll() is not None:
                raise RuntimeError("ComfyUI stopped while starting. Open Logs to see why.")
            time.sleep(1.0)
        if cancelled():
            return False
        raise RuntimeError("Timed out waiting for ComfyUI. Open Logs to see why.")

    # --- models used from this computer without copying them ---
    def in_place(self) -> dict:
        """{"category/filename": path} for this computer, without files that are gone."""
        return {k: v for k, v in (self.machine.get("in_place") or {}).items() if Path(v).is_file()}

    def model_path(self, category: str, filename: str) -> Path | None:
        """Where a model really is: in Lumira's folder, or used in place on this computer."""
        own = MODELS_DIR / category / filename
        if own.exists() and own.stat().st_size > 1024 * 1024:
            return own
        path = self.in_place().get(f"{category}/{filename}")
        return Path(path) if path else None

    def model_files(self, category: str) -> list[str]:
        names = list_local_files(category)
        extra = [k.split("/", 1)[1] for k in self.in_place() if k.startswith(category + "/")]
        return names + sorted(n for n in extra if n not in names)

    def comfy_name(self, category: str, filename: str) -> str:
        """The name ComfyUI knows the file by. In-place files keep the name they have on this computer."""
        path = self.model_path(category, filename)
        return path.name if path else filename

    def set_output_dir(self, saved: str):
        """Folders inside Lumira travel with the stick; others belong to this computer only."""
        value = serialize_output_dir(resolve_output_dir(saved))
        if Path(value).is_absolute():
            self.machine["output_dir"] = value
        else:
            self.machine.pop("output_dir", None)
            self.cfg["output_rel"] = value
        plat.save_machine_settings(ROOT_DIR, self.machine)


    @property
    def comfy_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    @property
    def vision_base(self) -> str:
        return self.cfg.get("vision_api", "http://127.0.0.1:8080/v1").rstrip("/")

    @property
    def output_dir(self) -> Path:
        own = self.machine.get("output_dir", "")
        if own and Path(own).is_dir():
            return Path(own)
        return resolve_output_dir(self.cfg.get("output_rel", ""))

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
        with self.lock:
            if self.backend_proc and self.backend_proc.poll() is None:
                return True, "Already running"
            if not self.engine_ready():
                raise RuntimeError("The engine for this system is not installed yet. Click Setup first.")
            problem = "" if EXTRA_COMFY_ARGS else gpu_problem()
            if problem:
                raise RuntimeError(problem)
            ensure_dirs()
            write_extra_model_paths(self.in_place())
            out_dir = self.output_dir
            out_dir.mkdir(parents=True, exist_ok=True)
            self.port = free_port(int(self.cfg.get("comfy_port", 8188)))
            cmd = [
                COMFY_PY, "-s", COMFY_RUNNER, COMFY_DIR, "main.py",
                "--listen", "127.0.0.1", "--port", self.port, "--disable-auto-launch",
                "--extra-model-paths-config", EXTRA_PATHS_FILE,
                "--user-directory", COMFY_USER_DIR,
                "--input-directory", INPUT_DIR,
                "--output-directory", out_dir,
                "--temp-directory", CACHE_DIR / "tmp",
            ]
            vendor = gpu_vendor()
            if vendor in ("amd", "intel"):
                cmd.append("--use-pytorch-cross-attention")
            gpu_info = get_gpu_usage()
            if vendor == "apple" and gpu_info and 0 < gpu_info[1] <= 16384:
                cmd.append("--lowvram")
            elif gpu_info and 0 < gpu_info[1] <= 8192:
                cmd.append("--lowvram")
            cmd.extend(EXTRA_COMFY_ARGS)
            with open(BACKEND_LOG, "w", encoding="utf-8", errors="replace") as log_file:
                self.backend_proc = plat.popen_group(cmd, cwd=str(COMFY_DIR), env=plat.portable_env(ROOT_DIR),
                                                     stdin=subprocess.PIPE, stdout=log_file, stderr=subprocess.STDOUT)
            if self.ws:
                self.ws.stop()
            self.ws = MiniWebSocketClient("127.0.0.1", self.port, self.client_id, self._on_ws)
            self.ws.start()
            return True, "Starting ComfyUI backend..."

    def stop_backend(self):
        with self.lock:
            proc, self.backend_proc = self.backend_proc, None
        if self.ws:
            self.ws.stop()
            self.ws = None
        if proc is None or proc.poll() is not None:
            return True, "Not running"
        plat.stop_process(proc)
        return True, "Stopped"

    def shutdown(self):
        """Stops everything, so the stick can be ejected."""
        if self.quitting:
            return
        self.quitting = True
        for flag in (self.pause_dl, self.stop_scan, self.stop_copy, self.cancel_gen):
            flag.set()
        if self.window:
            self.window.close()
        self.stop_backend()
        plat.stop_all()
        URL_FILE.unlink(missing_ok=True)
        if self.cfg.get("auto_clean_inputs", True):
            for fp in INPUT_DIR.glob("studio_ref_*"):
                try:
                    fp.unlink(missing_ok=True)
                except OSError:
                    pass
        shutil.rmtree(CACHE_DIR / "tmp", ignore_errors=True)
        os._exit(0)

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
        if not self.model_path("text_encoders", clip):
            clip = (self.model_files("text_encoders") or [clip])[0]
        lora_name = self.comfy_name("loras", lora_name)
        unet = self.comfy_name("diffusion_models", unet)
        clip = self.comfy_name("text_encoders", clip)
        vae = self.comfy_name("vae", vae)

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
                plat.stop_process(self.cap_proc)
            self.cap_proc = None
            self.cap_engine = None

    def _caption_log(self):
        # A file, not a pipe: a chatty library would fill a pipe nobody reads and hang.
        return open(LOGS_DIR / "caption.log", "w", encoding="utf-8", errors="replace")

    def _caption_error(self, limit: int) -> str:
        try:
            return (LOGS_DIR / "caption.log").read_text(encoding="utf-8", errors="replace").strip()[-limit:]
        except OSError:
            return ""

    def extract_with_warm(self, image_path: Path, engine: str, keep_warm: bool, mode: str = "general") -> tuple[bool, str]:
        label = "JoyCaption Beta One 4-bit" if engine == "joycaption" else "Florence-2-large"
        self.extract = {"active": True, "text": f"Starting {label}..."}
        try:
            if not keep_warm:
                self.unload_captioner()
                proc = plat.popen_group(
                    [COMFY_PY, "-s", CAPTION_HELPER, "--image", image_path, "--cache-dir", CAPTION_CACHE, "--engine", engine, "--mode", mode],
                    env=plat.portable_env(ROOT_DIR), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=self._caption_log(),
                    text=True, encoding="utf-8", errors="replace",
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
                    return False, self._caption_error(600) or f"Exit {rc}"
                return (True, result_text) if result_text else (False, f"{label} returned empty caption")

            with self.cap_lock:
                if self.cap_proc is None or self.cap_proc.poll() is not None or self.cap_engine != engine:
                    if self.cap_proc and self.cap_proc.poll() is None:
                        plat.stop_process(self.cap_proc)
                    self.extract["text"] = f"Loading {label} into warm memory..."
                    self.cap_proc = plat.popen_group(
                        [COMFY_PY, "-s", CAPTION_HELPER, "--serve", "--cache-dir", CAPTION_CACHE, "--engine", engine],
                        env=plat.portable_env(ROOT_DIR), stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=self._caption_log(),
                        text=True, encoding="utf-8", errors="replace",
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
                        err = self._caption_error(500) or "Failed to start warm worker"
                        self.cap_proc = None
                        return False, err

                self.extract["text"] = f"Analyzing image with warm {label}..."
                self.cap_proc.stdin.write(json.dumps({"image": str(image_path), "mode": mode}) + "\n")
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

    def enqueue_describe(self, category: str, aid: str, mode: str = "") -> bool:
        """Queues JoyCaption description safely so it NEVER collides with ComfyUI VRAM."""
        key = f"{category}/{aid}"
        cat_to_mode = {
            "characters": "character",
            "scenes": "scene_blueprint",
            "clothing": "clothing",
            "items": "item",
            "environments": "environment",
        }
        use_mode = mode if mode in ("general", "character", "scene", "scene_blueprint", "clothing", "item", "environment") else cat_to_mode.get(category, "general")
        with self.desc_lock:
            if self.desc_current == key or any(f"{q['category']}/{q['id']}" == key for q in self.desc_queue):
                return False
            self.desc_queue.append({"category": category, "id": aid, "mode": use_mode})
            if self.desc_thread is None or not self.desc_thread.is_alive():
                self.desc_thread = threading.Thread(target=self._describe_worker, daemon=True)
                self.desc_thread.start()
        return True

    def _describe_worker(self):
        while True:
            with self.desc_lock:
                if not self.desc_queue:
                    self.desc_current = ""
                    return
                if self.gen["active"]:
                    # Wait politely until ComfyUI finishes to avoid VRAM collisions!
                    wait_only = True
                else:
                    job = self.desc_queue.pop(0)
                    self.desc_current = f"{job['category']}/{job['id']}"
                    wait_only = False
            if wait_only:
                time.sleep(1.5)
                continue
            try:
                cat, aid, mode = job["category"], job["id"], job["mode"]
                adir = inside(LIBRARY_DIR, cat, aid)
                meta_p = adir / "meta.json" if adir else None
                if not adir or not meta_p.exists():
                    continue
                meta = load_json(meta_p, {})
                refs = meta.get("refs") or []
                if not refs:
                    continue
                target_fp = inside(adir, refs[0])
                if not target_fp or not target_fp.is_file():
                    continue
                engine = self.cfg.get("captioner_engine", "joycaption")
                keep_warm = bool(self.cfg.get("keep_captioner_warm", False))
                ok, out = self.extract_with_warm(target_fp, engine, keep_warm, mode=mode)
                if ok and out:
                    cur = load_json(meta_p, meta)
                    cur["description"] = out
                    save_json(meta_p, cur)
            except Exception:
                pass
            finally:
                with self.desc_lock:
                    self.desc_current = ""

    def desc_state_for(self, category: str, aid: str) -> str:
        key = f"{category}/{aid}"
        with self.desc_lock:
            if self.desc_current == key:
                return "running"
            if any(f"{q['category']}/{q['id']}" == key for q in self.desc_queue):
                return "queued"
        return ""

    def maybe_strip_metadata(self, data: bytes) -> bytes:
        if not self.cfg.get("strip_metadata", False):
            return data
        try:
            import io
            from PIL import Image as _PILImage
            from PIL.PngImagePlugin import PngInfo as _PngInfo
            with _PILImage.open(io.BytesIO(data)) as im:
                out = io.BytesIO()
                im.save(out, format="PNG", pnginfo=_PngInfo())
                return out.getvalue()
        except Exception:
            return data

    def run_upscale(self, filename: str, scale_factor: float = 0.5):
        if self.gen["active"]:
            return False, "Another job is running"
        src = inside(self.output_dir, filename)
        if not src or not src.exists():
            return False, "Image not found"
        if not self.model_path("upscale_models", "RealESRGAN_x4plus.pth"):
            return False, "Upscaler not installed yet. Download 'RealESRGAN x4plus' in Models."
        self.unload_captioner()
        staged_name = f"studio_up_{int(time.time()*1000)}_{filename}"
        shutil.copy2(src, INPUT_DIR / staged_name)
        self.gen.update({"active": True, "progress": 15, "text": "Upscaling 2×...", "error": None, "is_draft": False, "draft_items": []})

        def worker():
            t0 = time.perf_counter()
            try:
                self.wait_backend()
                wf = {
                    "1": {"class_type": "LoadImage", "inputs": {"image": staged_name}},
                    "2": {"class_type": "UpscaleModelLoader", "inputs": {"model_name": self.comfy_name("upscale_models", "RealESRGAN_x4plus.pth")}},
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
                            raise RuntimeError(comfy_error(entry["status"]))
                        imgs = ((entry.get("outputs") or {}).get("12") or {}).get("images") or []
                        if imgs:
                            info = imgs[0]
                            data = http_bytes(f"{self.comfy_url}/view?filename={urllib.parse.quote(info['filename'])}&subfolder={urllib.parse.quote(info.get('subfolder',''))}&type={info.get('type','output')}")
                            save_path = self.output_dir / info["filename"]
                            if not save_path.exists():
                                save_path.write_bytes(self.maybe_strip_metadata(data))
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

        ref_filenames = [r for r in (body.get("ref_files") or []) if plain_name(r) and (INPUT_DIR / r).exists()][:4]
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
                if not self.backend_up():
                    self.gen["text"] = "Starting ComfyUI (the first time from a stick takes longer)..."
                    if not self.wait_backend(self.cancel_gen.is_set):
                        self.gen["text"] = "Cancelled"
                        return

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
                                raise RuntimeError(comfy_error(entry["status"]))
                            imgs = ((entry.get("outputs") or {}).get("12") or {}).get("images") or []
                            if imgs:
                                info = imgs[0]
                                data = http_bytes(f"{self.comfy_url}/view?filename={urllib.parse.quote(info['filename'])}&subfolder={urllib.parse.quote(info.get('subfolder',''))}&type={info.get('type','output')}")
                                save_path = out_dir / info["filename"]
                                if not save_path.exists():
                                    save_path.write_bytes(self.maybe_strip_metadata(data))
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
        snaps = hf_repo_dir(repo_id) / "snapshots"
        if not snaps.exists():
            return False
        # A model in several parts lists them in an index. Without all of them it is not finished.
        # An older version of the model may lie next to the current one, and does not matter here.
        current = model_scan.repo_snapshot(hf_repo_dir(repo_id))
        for index in current.glob("*.safetensors.index.json") if current else ():
            try:
                parts = set(load_json(index, {})["weight_map"].values())
            except (KeyError, TypeError, AttributeError):
                return False
            if not all((current / part).exists() for part in parts):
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

        chip = plat.apple_chip()
        vendor = gpu_vendor()
        is_alt_gpu = vendor in ("amd", "intel")
        cap_id = "florence-2-large" if is_alt_gpu else "joycaption-beta-one-4bit"
        cap_note = "Florence-2-large (recommended for AMD/Intel)" if is_alt_gpu else "JoyCaption Beta One 4-bit — best quality & uncensored"
        if chip:
            # Apple GPUs share the computer's memory and cannot run the W4A8 or FP8 files.
            gpu_name, vram_gb, tier = chip, ram_gb, "mac"
            tier_label = "Apple Silicon, experimental (INT8 + Florence-2-large)"
            rec_ids = {"omni-v0.2-int8", "qwen3vl-8b-int8", "qwen21-vae-bf16", "omni-v0.2-turbo-8step", "florence-2-large"}
        elif vram_gb >= 11.5:
            tier = "high"
            tier_label = f"Standard / High (BF16 + {cap_note})"
            rec_ids = {"omni-v0.2-bf16", "qwen3vl-8b-w4a8", "qwen21-vae-bf16", "omni-v0.2-turbo-8step", cap_id}
        elif vram_gb >= 7.5:
            tier = "mid"
            tier_label = f"Compact (INT8 + {cap_note})"
            rec_ids = {"omni-v0.2-int8", "qwen3vl-8b-w4a8", "qwen21-vae-bf16", "omni-v0.2-turbo-8step", cap_id}
        else:
            tier = "low"
            tier_label = "Minimal (Low VRAM + Florence-2-large)"
            rec_ids = {"omni-v0.2-fp8", "qwen3vl-8b-w4a8", "qwen21-vae-bf16", "omni-v0.2-turbo-8step", "florence-2-large"}

        cat = load_json(CATALOG_FILE, {})
        all_items = []
        for cname in ("diffusion_models", "text_encoders", "vae", "loras", "captioners", "upscale_models"):
            for it in (cat.get(cname) or []):
                if it.get("category") == "captioners":
                    installed = self.is_hf_repo_installed(it["filename"])
                else:
                    installed = self.model_path(it["category"], it["filename"]) is not None
                entry = dict(it)
                entry["installed"] = installed
                entry["recommended"] = it.get("id") in rec_ids
                all_items.append(entry)

        rec_missing_gb = round(sum(float(i.get("size_gb") or 0) for i in all_items if i["recommended"] and not i["installed"]), 2)
        return {
            "system": {"gpu_name": gpu_name, "vram_gb": vram_gb, "ram_gb": ram_gb, "free_disk_gb": free_gb, "tier": tier, "tier_label": tier_label, "problem": gpu_problem()},
            "items": all_items,
            "engine_ready": self.engine_ready(),
            "engines": engine_setup.status(ROOT_DIR, recommended_engine_key()),
            "gpu_vendor": vendor,
            "recommended_engine": recommended_engine_key(),
            "recommended_missing_gb": rec_missing_gb,
            "all_recommended_installed": rec_missing_gb == 0,
        }

    def start_download(self, items: list[dict], max_workers: int = 3):
        if self.dl["active"]:
            return False, "A download is already running"
        self.pause_dl.clear()
        self.dl.update({"active": True, "progress": 0, "text": f"Starting {len(items)} download(s)...", "error": None})

        def worker():
            from concurrent.futures import ThreadPoolExecutor, as_completed
            dl_lock = threading.Lock()
            t_global = time.perf_counter()
            per_item: dict[str, dict] = {}
            for idx, it in enumerate(items):
                key = f"{idx}:{it.get('id', it['filename'])}"
                est = int(float(it.get("size_bytes") or 0) or float(it.get("size_gb") or 1.0) * (1024**3))
                per_item[key] = {"done": 0, "added": 0, "total": est, "active": False, "label": it.get("filename", "")}

            def update_aggregate():
                with dl_lock:
                    total_b = sum(max(1, v["total"]) for v in per_item.values())
                    done_b = sum(min(v["total"], v["done"]) for v in per_item.values())
                    added_b = sum(v["added"] for v in per_item.values())
                    active_cnt = sum(1 for v in per_item.values() if v["active"])
                    finished_cnt = sum(1 for v in per_item.values() if v.get("finished"))
                    pct = min(99.5, (done_b / max(1, total_b)) * 100.0)
                    spd = added_b / max(0.001, time.perf_counter() - t_global) / (1024 * 1024)
                    self.dl["progress"] = round(pct, 1)
                    if active_cnt > 1:
                        self.dl["text"] = f"Downloading {active_cnt} files ({finished_cnt}/{len(items)} done) • {pct:.1f}% • {spd:.1f} MB/s"
                    else:
                        cur = next((v["label"] for v in per_item.values() if v["active"]), "")
                        self.dl["text"] = f"[{finished_cnt + 1}/{len(items)}] {cur} • {pct:.1f}% • {spd:.1f} MB/s"

            def download_one(idx: int, it: dict):
                key = f"{idx}:{it.get('id', it['filename'])}"
                if self.pause_dl.is_set():
                    return
                with dl_lock:
                    per_item[key]["active"] = True
                try:
                    if it.get("category") == "captioners":
                        repo_id = it["filename"]
                        size_gb = float(it.get("size_gb") or 5.5)
                        hub_dir = CAPTION_CACHE / "hub"
                        hub_dir.mkdir(parents=True, exist_ok=True)
                        repo = hf_repo_dir(repo_id)
                        if not self.extract["active"]:
                            drop_unfinished(repo)
                        base_bytes = downloaded_bytes(repo)
                        with dl_lock:
                            per_item[key]["total"] = int(size_gb * 1024**3)
                            per_item[key]["done"] = base_bytes
                        update_aggregate()
                        env = plat.portable_env(ROOT_DIR)
                        code = "import sys; from huggingface_hub import snapshot_download; snapshot_download(sys.argv[1], cache_dir=sys.argv[2])"
                        proc = plat.popen_group([COMFY_PY, "-s", "-c", code, repo_id, hub_dir], env=env, stdin=subprocess.DEVNULL,
                                                stdout=subprocess.DEVNULL, stderr=self._caption_log())
                        while proc.poll() is None:
                            if self.pause_dl.wait(1.0):
                                plat.stop_process(proc)
                                if not self.extract["active"]:
                                    drop_unfinished(repo)
                                return
                            have = downloaded_bytes(repo)
                            with dl_lock:
                                per_item[key]["done"] = have
                                per_item[key]["added"] = max(0, have - base_bytes)
                            update_aggregate()
                        if proc.returncode != 0:
                            raise RuntimeError(self._caption_error(500) or "Download failed")
                        with dl_lock:
                            per_item[key]["done"] = per_item[key]["total"]
                            per_item[key]["finished"] = True
                        update_aggregate()
                        return

                    dest_dir = MODELS_DIR / it["category"]
                    dest_dir.mkdir(parents=True, exist_ok=True)
                    dest = dest_dir / it["filename"]
                    part = dest.with_suffix(dest.suffix + ".part")
                    if dest.exists() and dest.stat().st_size > 1024 * 1024:
                        with dl_lock:
                            per_item[key]["done"] = per_item[key]["total"]
                            per_item[key]["finished"] = True
                        update_aggregate()
                        return
                    want = int(it.get("size_bytes") or 0)
                    if want >= 4 * 1024**3 and plat.is_fat32(dest_dir):
                        raise RuntimeError("This drive is FAT32, which cannot hold files over 4 GB. Format it as exFAT and try again.")
                    if want and part.exists() and part.stat().st_size >= want:
                        part.unlink()
                    existing = part.stat().st_size if part.exists() else 0
                    headers = {"User-Agent": "Lumira-Studio-Portable/1.0"}
                    if existing > 0:
                        headers["Range"] = f"bytes={existing}-"
                    req = Request(it["url"], headers=headers)
                    with urlopen(req, timeout=45) as resp:
                        if existing > 0 and getattr(resp, "status", 200) == 200:
                            existing = 0
                        cl = resp.headers.get("Content-Length")
                        total = existing + int(cl) if cl and cl.isdigit() else per_item[key]["total"]
                        dl = existing
                        with dl_lock:
                            per_item[key]["total"] = total
                            per_item[key]["done"] = dl
                        with part.open("ab" if existing > 0 else "wb") as f:
                            while True:
                                if self.pause_dl.is_set():
                                    return
                                chunk = resp.read(1024 * 1024)
                                if not chunk:
                                    break
                                f.write(chunk)
                                dl += len(chunk)
                                with dl_lock:
                                    per_item[key]["done"] = dl
                                    per_item[key]["added"] = max(0, dl - existing)
                                update_aggregate()
                    if total and dl != total:
                        raise RuntimeError(f"{it['filename']} stopped early. Press Download again to continue.")
                    if it.get("sha256"):
                        self.dl["text"] = f"Checking {it['filename']}..."
                        digest = model_scan.sha256_of(part, stop=self.pause_dl.is_set)
                        if not digest:
                            return
                        if digest != it["sha256"]:
                            part.unlink()
                            raise RuntimeError(f"{it['filename']} arrived damaged and was removed. Press Download again.")
                    os.replace(part, dest)
                    with dl_lock:
                        per_item[key]["done"] = per_item[key]["total"]
                        per_item[key]["finished"] = True
                    update_aggregate()
                finally:
                    with dl_lock:
                        per_item[key]["active"] = False

            try:
                workers = max(1, min(max_workers, len(items)))
                with ThreadPoolExecutor(max_workers=workers) as ex:
                    futs = [ex.submit(download_one, idx, it) for idx, it in enumerate(items)]
                    for fut in as_completed(futs):
                        fut.result()
                if self.pause_dl.is_set():
                    self.dl["text"] = "Paused (partial files kept)"
                    return
                self.dl["progress"] = 100
                self.dl["text"] = "All downloads complete!"
            except Exception as exc:
                self.pause_dl.set()
                self.dl["error"] = str(exc)
                self.dl["text"] = f"Error: {exc}"
            finally:
                self.dl["active"] = False
                self.dl["item_id"] = None

        threading.Thread(target=worker, daemon=True).start()
        return True, "Download started"

    # --- finding models already on this computer ---
    def start_scan(self):
        if self.scan["active"]:
            return False, "Already looking"
        self.stop_scan.clear()
        self.scan = {"active": True, "text": "Looking for models on this computer...", "results": [], "error": None, "done": False}

        def worker():
            state = self.scan
            try:
                found = model_scan.scan(load_json(CATALOG_FILE, {}), ROOT_DIR, self.machine.get("scan_folders") or [],
                                        progress=lambda t: state.update(text=t), stop=self.stop_scan.is_set)
                for f in found:
                    f["installed"] = (self.is_hf_repo_installed(f["filename"]) if f["repo"]
                                      else self.model_path(f["category"], f["filename"]) is not None)
                    f["can_use_in_place"] = not f["repo"] and self._in_place_ok(f)
                    if f["repo"]:
                        f["in_place_reason"] = "copy only — HF repo folder"
                    elif not f["can_use_in_place"]:
                        f["in_place_reason"] = "copy only — filename already exists in Lumira"
                    else:
                        f["in_place_reason"] = ""
                gb = sum(f["size_bytes"] for f in found) / 1024**3
                state.update(results=found, done=True,
                             text=f"Found {len(found)} model(s), {gb:.1f} GB you don't need to download." if found
                             else "No models Lumira can use were found on this computer.")
            except Exception as exc:
                state.update(error=str(exc), text=f"Scan error: {exc}")
            finally:
                state["active"] = False

        threading.Thread(target=worker, daemon=True).start()
        return True, "Scan started"

    def _in_place_ok(self, found: dict) -> bool:
        """ComfyUI goes by file name, so a name that is already taken can only be copied."""
        name, cat = Path(found["path"]).name, found["category"]
        if Path(name).suffix.lower() not in (".safetensors", ".ckpt", ".pt", ".pth"):
            return False
        others = [Path(v).name for k, v in self.in_place().items() if k.startswith(cat + "/") and k != f"{cat}/{found['filename']}"]
        return name not in others and name not in list_local_files(cat)

    def _scanned(self, ids) -> list[dict]:
        return [f for f in self.scan["results"] if f["id"] in set(ids)]

    def use_in_place(self, ids) -> int:
        saved = dict(self.machine.get("in_place") or {})
        count = 0
        for f in self._scanned(ids):
            if not f["repo"] and self._in_place_ok(f):
                saved[f"{f['category']}/{f['filename']}"] = f["path"]
                self.machine["in_place"] = saved
                f["installed"] = True
                count += 1
        plat.save_machine_settings(ROOT_DIR, self.machine)
        self.stop_backend()  # it reads the folder list when it starts
        return count

    def copy_found(self, ids):
        found = self._scanned(ids)
        jobs = [(a, b) for f in found for a, b in model_scan.copy_jobs(f, MODELS_DIR)]

        def work(report):
            total = sum(a.stat().st_size for a, _ in jobs)
            if any(a.stat().st_size >= 4 * 1024**3 for a, _ in jobs) and plat.is_fat32(MODELS_DIR):
                raise RuntimeError("This drive is FAT32, which cannot hold files over 4 GB. Format it as exFAT and try again.")
            free = shutil.disk_usage(str(MODELS_DIR)).free
            if total > free:
                raise RuntimeError(f"Not enough space: {total / 1024**3:.1f} GB needed, {free / 1024**3:.1f} GB free.")
            done = 0
            for src, dest in jobs:
                dest.parent.mkdir(parents=True, exist_ok=True)
                part = dest.with_name(dest.name + ".part")
                with src.open("rb") as fin, part.open("wb") as fout:
                    while chunk := fin.read(4 * 1024 * 1024):
                        if self.stop_copy.is_set():
                            fout.close()
                            part.unlink(missing_ok=True)
                            return "Copy cancelled"
                        fout.write(chunk)
                        done += len(chunk)
                        report(done, total, src.name)
                os.replace(part, dest)
            for f in found:
                f["installed"] = True
            return f"Copied {len(found)} model(s) to Lumira"

        return self._start_copy(work) if jobs else (False, "Nothing to copy")

    def mirror_to(self, target: Path):
        def work(report):
            finished = plat.mirror_folder(ROOT_DIR, target, report, self.stop_copy.is_set)
            if finished:
                plat.copy_launchers(ROOT_DIR, target)
            return f"Copy finished: {target}" if finished else "Copy cancelled"
        return self._start_copy(work)

    def _start_copy(self, work):
        if self.copy["active"]:
            return False, "Another copy is running"
        self.stop_copy.clear()
        self.copy = {"active": True, "progress": 0, "text": "Preparing copy...", "error": None}

        def report(done, total, name):
            self.copy.update(progress=round(done / max(1, total) * 100, 1),
                             text=f"{done / 1024**3:.1f} of {total / 1024**3:.1f} GB • {name}")

        def worker():
            try:
                self.copy.update(text=work(report), progress=100)
            except Exception as exc:
                self.copy.update(error=str(exc), text=f"Copy error: {exc}")
            finally:
                self.copy["active"] = False

        threading.Thread(target=worker, daemon=True).start()
        return True, "Copy started"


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
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0")
        self.end_headers()
        self.wfile.write(data)

    def _read_json(self):
        ln = int(self.headers.get("Content-Length", 0))
        if ln <= 0:
            return {}
        return json.loads(self.rfile.read(ln).decode("utf-8"))

    def _allowed(self) -> bool:
        """
        Only Lumira's own page may talk to this server. Without this, any web site open in the
        browser could send it commands, or reach it through a host name pointed at 127.0.0.1.
        """
        port = self.server.server_address[1]
        hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        origin = self.headers.get("Origin")
        if self.headers.get("Host", "") in hosts and (origin is None or origin in {f"http://{h}" for h in hosts}):
            return True
        self.send_error(403)
        return False

    def do_GET(self):
        if not self._allowed():
            return
        STATE.closing_at = 0.0
        parsed = urllib.parse.urlparse(self.path)
        p = parsed.path
        qs = urllib.parse.parse_qs(parsed.query)

        if p in ("/", "/index.html"):
            return self._send_file(WEB_DIR / "index.html", "text/html; charset=utf-8")
        if p.startswith("/static/"):
            fp = inside(WEB_DIR, p[len("/static/"):])
            return self._send_file(fp) if fp else self.send_error(404)
        if p == "/api/status":
            gpu = get_gpu_usage()
            ram = get_ram_usage()
            return self._send_json({
                "comfy_online": STATE.backend_up(),
                "comfy_url": STATE.comfy_url,
                "gpu": {"used": gpu[0], "total": gpu[1], "util": gpu[2], "temp": gpu[3], "name": gpu[4], "driver": gpu[5]} if gpu else None,
                "ram": {"used": round(ram[0], 1), "total": round(ram[1], 1), "pct": ram[2]} if ram else None,
                "gen": STATE.gen,
                "extract": STATE.extract,
                "dl": STATE.dl,
                "copy": STATE.copy,
                "engine_ready": STATE.engine_ready(),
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
                    "diffusion_models": STATE.model_files("diffusion_models"),
                    "text_encoders": STATE.model_files("text_encoders"),
                    "vae": STATE.model_files("vae"),
                    "loras": STATE.model_files("loras"),
                },
            })
        if p == "/api/scan":
            return self._send_json({**STATE.scan, "folders": STATE.machine.get("scan_folders") or [], "in_place": STATE.in_place()})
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
                        real = STATE.model_path(it["category"], it["filename"])
                        it["installed"] = real is not None
                        it["in_place"] = str(real) if real and real != dest else ""
                        it["installed_gb"] = round(real.stat().st_size / (1024**3), 2) if real else 0
                        it["partial_gb"] = round(part.stat().st_size / (1024**3), 2) if (not it["installed"] and part.exists()) else 0
            return self._send_json({"catalog": cat, "models_dir": str(MODELS_DIR)})
        if p == "/api/library":
            cat_filter = (qs.get("cat", ["all"])[0] or "all").lower()
            q = (qs.get("q", [""])[0] or "").lower()
            tag_filter = (qs.get("tag", [""])[0] or "").strip().lower()
            counts = {"all": 0}
            tag_set = set()
            for c in LIBRARY_CATS:
                cdir = LIBRARY_DIR / c
                cnt = 0
                if cdir.exists():
                    for sub in cdir.iterdir():
                        mp = sub / "meta.json"
                        if sub.is_dir() and mp.exists():
                            cnt += 1
                            for tg in (load_json(mp, {}).get("tags") or []):
                                if tg:
                                    tag_set.add(str(tg).strip().lower())
                counts[c] = cnt
                counts["all"] += cnt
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
                        item_tags = [str(t).strip().lower() for t in (m.get("tags") or []) if str(t).strip()]
                        if tag_filter and tag_filter not in item_tags:
                            continue
                        if q and q not in (m.get("name", "") + " " + m.get("description", "") + " " + " ".join(item_tags)).lower():
                            continue
                        m["category"] = c
                        m["id"] = sub.name
                        m["tags"] = item_tags
                        m["sheet_job"] = STATE.sheet_jobs.get(sub.name)
                        m["desc_state"] = STATE.desc_state_for(c, sub.name)
                        items.append(m)
            return self._send_json({"items": items, "counts": counts, "all_tags": sorted(tag_set), "library_dir": str(LIBRARY_DIR)})
        if p.startswith("/api/library_img/"):
            parts = urllib.parse.unquote(p[len("/api/library_img/"):]).split("/")
            fp = inside(LIBRARY_DIR, *parts) if len(parts) == 3 and parts[0] in LIBRARY_CATS else None
            if fp:
                return self._send_file(fp)
            self.send_error(404)
            return
        if p == "/api/favorites":
            return self._send_json({"favorites": load_json(FAVORITES_FILE, [])})
        if p == "/api/library/export":
            import io
            cat_filter = (qs.get("cat", ["all"])[0] or "all").lower()
            cats = LIBRARY_CATS if cat_filter == "all" else ((cat_filter,) if cat_filter in LIBRARY_CATS else None)
            if cats is None:
                return self._send_json({"ok": False, "error": "Invalid category"}, 400)
            buf = io.BytesIO()
            asset_count = 0
            with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
                for c in cats:
                    cdir = LIBRARY_DIR / c
                    if not cdir.exists():
                        continue
                    for sub in sorted(cdir.iterdir()):
                        if sub.is_dir() and (sub / "meta.json").exists():
                            asset_count += 1
                            for fp in sub.rglob("*"):
                                if fp.is_file():
                                    zf.write(fp, arcname=f"library/{c}/{sub.name}/{fp.relative_to(sub).as_posix()}")
                manifest = {"format": "lumira-library-export", "version": 1, "category": cat_filter, "asset_count": asset_count, "exported_at": time.strftime("%Y-%m-%d %H:%M")}
                zf.writestr("lumira_library_manifest.json", json.dumps(manifest, indent=2))
            data = buf.getvalue()
            label = "all" if cat_filter == "all" else cat_filter
            fname = f"lumira_library_{label}_{time.strftime('%Y%m%d_%H%M%S')}.zip"
            self.send_response(200)
            self.send_header("Content-Type", "application/zip")
            self.send_header("Content-Disposition", f'attachment; filename="{fname}"')
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        if p == "/api/gallery":
            q = (qs.get("q", [""])[0] or "").lower()
            fav_only = (qs.get("fav", ["0"])[0] or "0") == "1"
            favs = set(load_json(FAVORITES_FILE, []))
            out_dir = STATE.output_dir
            files = []
            if out_dir.exists():
                for fp in sorted(out_dir.iterdir(), key=lambda x: x.stat().st_mtime, reverse=True):
                    if fp.is_file() and not fp.name.startswith("._") and fp.suffix.lower() in IMAGE_EXTS and (not q or q in fp.name.lower()):
                        is_fav = fp.name in favs
                        if fav_only and not is_fav:
                            continue
                        files.append({"name": fp.name, "size_kb": round(fp.stat().st_size / 1024), "mtime": int(fp.stat().st_mtime), "favorite": is_fav})
            return self._send_json({"files": files[:120], "output_dir": str(out_dir)})
        if p.startswith("/api/image/"):
            fp = inside(STATE.output_dir, urllib.parse.unquote(p[len("/api/image/"):]))
            return self._send_file(fp) if fp else self.send_error(404)
        if p.startswith("/api/image_clean/"):
            fp = inside(STATE.output_dir, urllib.parse.unquote(p[len("/api/image_clean/"):]))
            if not fp or not fp.is_file():
                self.send_error(404)
                return
            import io
            from PIL import Image as _PILImage
            from PIL.PngImagePlugin import PngInfo as _PngInfo
            try:
                with _PILImage.open(fp) as im:
                    buf = io.BytesIO()
                    im.save(buf, format="PNG", pnginfo=_PngInfo())
                    data = buf.getvalue()
            except Exception:
                data = fp.read_bytes()
            clean_name = f"clean_{fp.stem}.png"
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Disposition", f'attachment; filename="{clean_name}"')
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)
            return
        if p.startswith("/api/ref/"):
            fp = inside(INPUT_DIR, urllib.parse.unquote(p[len("/api/ref/"):]))
            return self._send_file(fp) if fp else self.send_error(404)
        if p == "/api/logs":
            if BACKEND_LOG.exists():
                txt = BACKEND_LOG.read_text(encoding="utf-8", errors="replace")
                return self._send_json({"log": txt[-20000:]})
            return self._send_json({"log": "No backend log yet."})
        if p == "/api/diagnostics":
            sizes = {k: round(folder_size_bytes(ROOT_DIR / k) / (1024**3), 2) for k in ("engine", "models", "output", "cache", "logs")}
            lib_mb = {c: round(folder_size_bytes(LIBRARY_DIR / c) / (1024**2), 2) for c in LIBRARY_CATS}
            engines = [d.name for d in sorted(ENGINE_DIR.iterdir()) if (d / "python").is_dir() and "-" in d.name]
            gpu_info = get_gpu_usage()
            vendor = gpu_vendor()
            return self._send_json({
                "root": str(ROOT_DIR),
                "sizes_gb": sizes,
                "library_mb": lib_mb,
                "system": recommended_engine_key(),
                "gpu_vendor": vendor,
                "gpu_name": gpu_info[4] if gpu_info else "None",
                "gpu_driver": gpu_info[5] if gpu_info else "",
                "hsa_override": amd_hsa_override() if vendor == "amd" else "",
                "hip_visible_devices": amd_discrete_index() if vendor == "amd" else "",
                "group_warning": linux_gpu_group_warning() if vendor == "amd" else "",
                "engine_ok": STATE.engine_ready(),
                "engines": engines,
                "filesystem": plat.filesystem_type(ROOT_DIR),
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
        if not self._allowed():
            return
        p = urllib.parse.urlparse(self.path).path
        if p == "/api/window":
            # Lumira was opened again while it runs, for example after its window was closed during a download.
            STATE.closing_at = 0.0
            threading.Thread(target=open_window, daemon=True).start()
            return self._send_json({"ok": True})
        if p == "/api/closing":
            # The page is going away. A reload asks for something again within seconds and clears this.
            STATE.closing_at = time.monotonic()
            return self._send_json({"ok": True})
        STATE.closing_at = 0.0
        body = self._read_json()

        if p == "/api/scan/start":
            ok, msg = STATE.start_scan()
            return self._send_json({"ok": ok, "message": msg})
        if p == "/api/scan/stop":
            STATE.stop_scan.set()
            return self._send_json({"ok": True})
        if p == "/api/scan/folder":
            folders = list(STATE.machine.get("scan_folders") or [])
            try:
                chosen = body.get("path") or plat.pick_folder("Choose a folder with models")
            except RuntimeError as exc:
                return self._send_json({"ok": False, "error": str(exc), "can_type": isinstance(exc, plat.NoFolderWindow)})
            if chosen and not Path(chosen).is_dir():
                return self._send_json({"ok": False, "error": "That folder does not exist"})
            if chosen and chosen not in folders:
                STATE.machine["scan_folders"] = folders + [chosen]
                plat.save_machine_settings(ROOT_DIR, STATE.machine)
            return self._send_json({"ok": bool(chosen), "folders": STATE.machine.get("scan_folders") or []})
        if p == "/api/scan/use":
            return self._send_json({"ok": True, "count": STATE.use_in_place(body.get("ids") or [])})
        if p == "/api/scan/copy":
            ok, msg = STATE.copy_found(body.get("ids") or [])
            return self._send_json({"ok": ok, "message": msg})
        if p == "/api/copy/cancel":
            STATE.stop_copy.set()
            return self._send_json({"ok": True})

        if p == "/api/backend/start":
            try:
                ok, msg = STATE.start_backend()
            except RuntimeError as exc:
                ok, msg = False, str(exc)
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
            fname = plain_name(body.get("name"))
            src = STATE.output_dir / fname
            if not fname or not src.is_file():
                return self._send_json({"ok": False, "error": "Output image not found"}, 404)
            dest_name = f"studio_ref_{int(time.time()*1000)}_{fname}"
            shutil.copy2(src, INPUT_DIR / dest_name)
            return self._send_json({"ok": True, "filename": dest_name})
        if p == "/api/metadata":
            fp = inside(STATE.output_dir, body.get("name"))
            meta = extract_comfy_metadata(fp) if fp else None
            return self._send_json({"ok": bool(meta), "metadata": meta})
        if p == "/api/delete_image":
            fp = inside(STATE.output_dir, body.get("name"))
            if fp:
                fp.unlink(missing_ok=True)
            return self._send_json({"ok": True})
        if p == "/api/gallery/batch_delete":
            names = body.get("names") or []
            removed = 0
            for n in names:
                fp = inside(STATE.output_dir, n)
                if fp and fp.is_file():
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
            if STATE.gen["active"]:
                return self._send_json({"ok": False, "error": "ComfyUI is currently generating. Wait for it to finish before extracting a prompt to avoid a VRAM crash."}, 409)
            fp = inside(INPUT_DIR, body.get("ref_file"))
            if not fp or not fp.is_file():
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
                fn = plain_name(body.get("output_file"))
                src = STATE.output_dir / fn
                if fn and src.is_file():
                    dst_name = f"ref_1{src.suffix or '.png'}"
                    shutil.copy2(src, adir / dst_name)
                    saved_refs.append(dst_name)
            elif source == "refs":
                for i, fn in enumerate((body.get("ref_files") or [])[:4], 1):
                    clean_fn = plain_name(fn)
                    src = INPUT_DIR / clean_fn
                    if clean_fn and src.is_file():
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
            raw_tags = body.get("tags") or []
            if isinstance(raw_tags, str):
                raw_tags = [t.strip().lower() for t in raw_tags.split(",") if t.strip()]
            meta = {"id": aid, "name": name, "category": cat, "description": desc, "tags": sorted(set(raw_tags)), "refs": saved_refs, "created_at": time.strftime("%Y-%m-%d %H:%M")}
            if body.get("fidelity"):
                meta["fidelity"] = str(body.get("fidelity"))
            # Detect natural dimensions & closest Lumira aspect ratio for Scenes (or any asset)
            try:
                from PIL import Image as _PILImage
                with _PILImage.open(adir / saved_refs[0]) as _im:
                    iw, ih = _im.size
                meta["width"], meta["height"] = iw, ih
                ratios = [("1:1", 1.0), ("3:4", 3 / 4), ("4:3", 4 / 3), ("9:16", 9 / 16), ("16:9", 16 / 9)]
                meta["aspect_ratio"] = min(ratios, key=lambda r: abs((iw / max(1, ih)) - r[1]))[0]
            except Exception:
                pass
            save_json(adir / "meta.json", meta)
            return self._send_json({"ok": True, "item": meta})
        if p == "/api/library/use":
            cat = (body.get("category") or "").lower()
            aid = plain_name(body.get("id"))
            adir = LIBRARY_DIR / cat / aid
            meta_p = adir / "meta.json"
            if cat not in LIBRARY_CATS or not aid or not meta_p.exists():
                return self._send_json({"ok": False, "error": "Asset not found"}, 404)
            meta = load_json(meta_p, {})
            req_ref = plain_name(body.get("ref")) if body.get("ref") else ""
            if req_ref and (adir / req_ref).is_file():
                ref_list = [req_ref]
            else:
                ref_list = (meta.get("refs") or [])[:4]
            staged = []
            for fn in ref_list:
                src = adir / fn
                if src.exists():
                    out_fn = f"studio_ref_{int(time.time()*1000)}_{aid}_{fn}"
                    shutil.copy2(src, INPUT_DIR / out_fn)
                    staged.append({"filename": out_fn, "name": f"{meta.get('name', aid)} ({fn})"})
            return self._send_json({
                "ok": True,
                "refs": staged,
                "description": meta.get("description", ""),
                "name": meta.get("name", aid),
                "category": cat,
                "aspect_ratio": meta.get("aspect_ratio"),
                "width": meta.get("width"),
                "height": meta.get("height"),
                "fidelity": meta.get("fidelity", "balanced"),
            })
        if p == "/api/library/update":
            old_cat = (body.get("old_category") or "characters").lower()
            new_cat = (body.get("category") or old_cat).lower()
            if new_cat not in LIBRARY_CATS:
                new_cat = old_cat
            aid = plain_name(body.get("id"))
            old_dir = LIBRARY_DIR / old_cat / aid
            meta_p = old_dir / "meta.json"
            if old_cat not in LIBRARY_CATS or not aid or not meta_p.exists():
                return self._send_json({"ok": False, "error": "Asset not found"}, 404)
            meta = load_json(meta_p, {})
            meta["name"] = (body.get("name") or meta.get("name", aid)).strip()
            meta["description"] = (body.get("description") or "").strip()
            meta["category"] = new_cat
            if "tags" in body:
                rt = body.get("tags") or []
                if isinstance(rt, str):
                    rt = [t.strip().lower() for t in rt.split(",") if t.strip()]
                meta["tags"] = sorted(set(rt))
            target_dir = old_dir
            if new_cat != old_cat:
                target_dir = LIBRARY_DIR / new_cat / aid
                target_dir.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(old_dir), str(target_dir))
            save_json(target_dir / "meta.json", meta)
            return self._send_json({"ok": True, "item": meta})
        if p == "/api/library/describe":
            if STATE.gen["active"]:
                return self._send_json({"ok": False, "error": "ComfyUI is currently generating. Wait for it to finish — or save the asset to queue its description safely."}, 409)
            src_type = body.get("source", "output")
            tmp_fp = None
            target_fp = None
            if src_type == "output":
                fn = plain_name(body.get("output_file"))
                target_fp = inside(STATE.output_dir, fn)
            elif src_type == "refs":
                rfs = body.get("ref_files") or []
                if rfs:
                    target_fp = inside(INPUT_DIR, rfs[0])
            elif src_type == "upload":
                data_url = body.get("data_url", "")
                if "," in data_url:
                    raw = base64.b64decode(data_url.split(",", 1)[1])
                    tmp_fp = INPUT_DIR / f"studio_desc_{int(time.time()*1000)}.png"
                    tmp_fp.write_bytes(raw)
                    target_fp = tmp_fp
            elif src_type == "edit":
                old_cat = (body.get("old_category") or body.get("category") or "characters").lower()
                aid = plain_name(body.get("id"))
                adir = LIBRARY_DIR / old_cat / aid
                meta_p = adir / "meta.json"
                if old_cat in LIBRARY_CATS and aid and meta_p.exists():
                    m = load_json(meta_p, {})
                    if m.get("refs"):
                        cand = adir / m["refs"][0]
                        if cand.is_file():
                            target_fp = cand
            if not target_fp or not target_fp.is_file():
                return self._send_json({"ok": False, "error": "No image available to describe"}, 400)
            engine = STATE.cfg.get("captioner_engine", "joycaption")
            keep_warm = bool(STATE.cfg.get("keep_captioner_warm", False))
            cat_to_mode = {
                "characters": "character",
                "scenes": "scene_blueprint",
                "clothing": "clothing",
                "items": "item",
                "environments": "environment",
            }
            req_cat = (body.get("category") or "").lower()
            valid_modes = ("general", "character", "scene", "scene_blueprint", "clothing", "item", "environment")
            desc_mode = body.get("mode") if body.get("mode") in valid_modes else cat_to_mode.get(req_cat, "general")
            try:
                ok, out = STATE.extract_with_warm(target_fp, engine, keep_warm, mode=desc_mode)
                return self._send_json({"ok": ok, "description": out if ok else "", "error": "" if ok else out, "mode": desc_mode})
            finally:
                if tmp_fp:
                    tmp_fp.unlink(missing_ok=True)
        if p == "/api/library/sheet5":
            cat = (body.get("category") or "characters").lower()
            aid = plain_name(body.get("id"))
            adir = LIBRARY_DIR / cat / aid
            meta_p = adir / "meta.json"
            if cat not in LIBRARY_CATS or not aid or not meta_p.exists():
                return self._send_json({"ok": False, "error": "Character not found"}, 404)
            meta = load_json(meta_p, {})
            if not (meta.get("refs") or []):
                return self._send_json({"ok": False, "error": "No reference image on this character"}, 400)
            src = adir / meta["refs"][0]
            staged_fn = f"studio_ref_sheet_{int(time.time()*1000)}_{src.name}"
            shutil.copy2(src, INPUT_DIR / staged_fn)
            all_angles = [
                ("front_closeup", "Front close-up portrait of the person from image 1, looking directly at the camera, clean neutral light-gray studio background, soft even studio lighting, preserve exact face, hair, and likeness. No phones, mirrors, or held objects."),
                ("three_quarter_left", "Three-quarter left view portrait of the person from image 1, clean neutral light-gray studio background, soft even studio lighting, preserve exact face, hair, and likeness. No phones, mirrors, or held objects."),
                ("three_quarter_right", "Three-quarter right view portrait of the person from image 1, clean neutral light-gray studio background, soft even studio lighting, preserve exact face, hair, and likeness. No phones, mirrors, or held objects."),
                ("side_profile", "Side profile view portrait of the person from image 1, clean neutral light-gray studio background, sharp facial contour, soft even studio lighting, preserve exact face, hair, and likeness. No phones, mirrors, or held objects."),
                ("full_body", "Full-body standing shot of the person from image 1, head to toe centered in frame, relaxed neutral pose, hands empty at sides, clean neutral light-gray studio background, soft even studio lighting, preserve exact face, hair, and likeness. No phones, mirrors, or held objects."),
            ]
            req_angles = body.get("angles")
            if isinstance(req_angles, list) and req_angles:
                req_set = {str(a) for a in req_angles}
                angles = [a for a in all_angles if a[0] in req_set]
            else:
                angles = all_angles
            if not angles:
                (INPUT_DIR / staged_fn).unlink(missing_ok=True)
                return self._send_json({"ok": False, "error": "No valid angles requested"}, 400)
            if STATE.gen["active"]:
                # Allow queuing another angle remake onto an active sheet job for this character
                cur_job = STATE.sheet_jobs.get(aid)
                if cur_job and cur_job.get("active") and isinstance(cur_job.get("queue"), list):
                    existing = {a[0] for a in cur_job["queue"]}
                    added = 0
                    for ang_tuple in angles:
                        if ang_tuple[0] not in existing:
                            cur_job["queue"].append(ang_tuple)
                            existing.add(ang_tuple[0])
                            cur_job["total"] = int(cur_job.get("total", 0)) + 1
                            added += 1
                    if added:
                        return self._send_json({"ok": True, "queued": True, "message": f"Queued {added} more angle(s)"})
                    return self._send_json({"ok": True, "queued": True, "message": "Angle already queued"})
                return self._send_json({"ok": False, "error": "Another generation is already running"}, 409)
            total = len(angles)
            STATE.unload_captioner()
            STATE.cancel_gen.clear()
            queue = list(angles)
            STATE.sheet_jobs[aid] = {"active": True, "done": 0, "total": total, "current": queue[0][0].replace("_", " "), "current_key": queue[0][0], "queue": queue, "error": None, "updated": int(time.time() * 1000)}
            STATE.gen.update({"active": True, "progress": 0, "text": f"Sheet 0/{total}: starting...", "batch_idx": 0, "batch_total": total, "error": None, "is_draft": False})

            def sheet_worker():
                t0 = time.perf_counter()
                try:
                    if not STATE.wait_backend(STATE.cancel_gen.is_set):
                        return
                    base_seed = random.randint(0, 2**32 - 1)
                    idx = 0
                    while True:
                        if STATE.cancel_gen.is_set():
                            return
                        job = STATE.sheet_jobs[aid]
                        if not job.get("queue"):
                            break
                        ang_name, ang_prompt = job["queue"].pop(0)
                        idx += 1
                        cur_total = max(idx, int(job.get("total", idx)))
                        label = ang_name.replace("_", " ")
                        job.update({"done": idx - 1, "total": cur_total, "current": label, "current_key": ang_name})
                        STATE.gen["batch_idx"] = idx
                        STATE.gen["batch_total"] = cur_total
                        STATE.gen["text"] = f"Sheet {idx}/{cur_total}: {label}..."
                        STATE.gen["progress"] = int(((idx - 1) / max(1, cur_total)) * 100)
                        w, h = (768, 1024) if ang_name == "full_body" else (768, 768)
                        body_cfg = {"prompt": ang_prompt, "negative_prompt": "phone, smartphone, mirror, held object, props, clutter, room background", "mode": "turbo8", "width": w, "height": h, "steps": 8, "cfg": 1.0, "denoise": 1.0, "ref_res": 768}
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
                                    raise RuntimeError(comfy_error(entry["status"]))
                                imgs = ((entry.get("outputs") or {}).get("12") or {}).get("images") or []
                                if imgs:
                                    info = imgs[0]
                                    data = http_bytes(f"{STATE.comfy_url}/view?filename={urllib.parse.quote(info['filename'])}&subfolder={urllib.parse.quote(info.get('subfolder',''))}&type={info.get('type','output')}")
                                    sheet_fn = f"sheet_{ang_name}.png"
                                    (adir / sheet_fn).write_bytes(STATE.maybe_strip_metadata(data))
                                    cur_meta = load_json(meta_p, meta)
                                    sheet_map = dict(cur_meta.get("sheet") or {})
                                    sheet_map[ang_name] = sheet_fn
                                    cur_meta["sheet"] = sheet_map
                                    save_json(meta_p, cur_meta)
                                    job.update({"done": idx, "total": max(idx, int(job.get("total", idx))), "current": label, "updated": int(time.time() * 1000)})
                                break
                    el = time.perf_counter() - t0
                    STATE.sheet_jobs[aid].update({"active": False, "current": "Done", "current_key": "", "error": None, "updated": int(time.time() * 1000)})
                    STATE.gen["progress"] = 100
                    STATE.gen["text"] = f"Character Sheet complete in {el:.1f}s!"
                except Exception as exc:
                    STATE.sheet_jobs[aid].update({"active": False, "current_key": "", "error": str(exc)})
                    STATE.gen["error"] = str(exc)
                    STATE.gen["text"] = f"Sheet error: {exc}"
                finally:
                    if STATE.sheet_jobs.get(aid, {}).get("active"):
                        STATE.sheet_jobs[aid]["active"] = False
                        STATE.sheet_jobs[aid]["current_key"] = ""
                    STATE.gen["active"] = False
                    (INPUT_DIR / staged_fn).unlink(missing_ok=True)

            threading.Thread(target=sheet_worker, daemon=True).start()
            return self._send_json({"ok": True, "message": f"Generating {total} variation(s) in background..."})
        if p == "/api/backup/export":
            bdir = ROOT_DIR / "backups"
            bdir.mkdir(parents=True, exist_ok=True)
            zpath = bdir / f"lumira_backup_{time.strftime('%Y%m%d_%H%M%S')}.zip"
            with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED) as zf:
                for cfg_f in (CONFIG_FILE, PRESETS_FILE, FAVORITES_FILE, HISTORY_FILE):
                    if cfg_f.exists():
                        zf.write(cfg_f, arcname=f"settings/{cfg_f.name}")
                if LIBRARY_DIR.exists():
                    for fp in LIBRARY_DIR.rglob("*"):
                        if fp.is_file():
                            zf.write(fp, arcname=fp.relative_to(ROOT_DIR).as_posix())
            return self._send_json({"ok": True, "path": str(zpath), "size_mb": round(zpath.stat().st_size / (1024**2), 2)})
        if p == "/api/library/set_primary":
            cat = (body.get("category") or "").lower()
            aid = plain_name(body.get("id"))
            ref_fn = plain_name(body.get("ref"))
            adir = inside(LIBRARY_DIR, cat, aid) if cat in LIBRARY_CATS else None
            ref_fp = inside(adir, ref_fn) if adir and ref_fn else None
            meta_p = adir / "meta.json" if adir else None
            if not adir or not meta_p.exists() or not ref_fp:
                return self._send_json({"ok": False, "error": "Asset or image not found"}, 404)
            meta = load_json(meta_p, {})
            refs = list(meta.get("refs") or [])
            if ref_fn not in refs:
                # Also allow promoting a saved Character Sheet variation
                sheet_vals = set((meta.get("sheet") or {}).values())
                if ref_fn not in sheet_vals or not ref_fp.is_file():
                    return self._send_json({"ok": False, "error": "Image not in asset"}, 404)
            else:
                refs.remove(ref_fn)
            refs.insert(0, ref_fn)
            meta["refs"] = refs
            save_json(meta_p, meta)
            return self._send_json({"ok": True, "item": meta})
        if p in ("/api/library/clean_character", "/api/library/clean_asset"):
            cat = (body.get("category") or "characters").lower()
            aid = plain_name(body.get("id"))
            adir = inside(LIBRARY_DIR, cat, aid) if cat in ("characters", "clothing", "items") else None
            meta_p = adir / "meta.json" if adir else None
            if not adir or not meta_p.exists():
                return self._send_json({"ok": False, "error": "Asset not found or cleaning not supported for this category"}, 404)
            if STATE.gen["active"]:
                return self._send_json({"ok": False, "error": "Another generation is already running"}, 409)
            meta = load_json(meta_p, {})
            refs = list(meta.get("refs") or [])
            if not refs:
                return self._send_json({"ok": False, "error": "No reference image on this asset"}, 400)
            src = inside(adir, refs[0])
            if not src or not src.is_file():
                return self._send_json({"ok": False, "error": "Reference image missing on disk"}, 404)
            staged_fn = f"studio_ref_clean_{int(time.time()*1000)}_{src.name}"
            shutil.copy2(src, INPUT_DIR / staged_fn)
            if cat == "clothing":
                clean_prompt = (
                    "Clean studio product flat-lay photo of ONLY the clothing/outfit from image 1 centered on a "
                    "plain neutral light-gray background. No person, no mannequin head, no hands, no face, no "
                    "props, no room background. Preserve the exact fabric, colors, patterns, and design."
                )
                neg_prompt = "person, face, head, hands, body, mirror, phone, room background, clutter"
            elif cat == "items":
                clean_prompt = (
                    "Clean studio product photograph of ONLY the main object/item from image 1 isolated and "
                    "centered on a plain neutral light-gray background. No hands, no person, no clutter, no room "
                    "background. Preserve the exact shape, material, colors, and details."
                )
                neg_prompt = "person, hands, face, clutter, room background, extra objects"
            else:
                clean_prompt = (
                    "Clean studio head-and-shoulders portrait of the person from image 1 against a plain neutral "
                    "light-gray studio background. Hands not visible, no phone, no held objects, no mirror, no props, "
                    "looking calmly toward the camera, soft even studio lighting. Preserve their exact face, eyes, "
                    "eyebrows, nose, lips, hair, skin tone, and likeness."
                )
                neg_prompt = "phone, smartphone, mirror, hand holding object, props, clutter"
            STATE.unload_captioner()
            STATE.cancel_gen.clear()
            STATE.gen.update({"active": True, "progress": 10, "text": f"Cleaning {meta.get('name', aid)}...", "batch_idx": 1, "batch_total": 1, "error": None, "is_draft": False})

            def clean_worker():
                try:
                    if not STATE.wait_backend(STATE.cancel_gen.is_set):
                        return
                    seed = random.randint(0, 2**32 - 1)
                    body_cfg = {"prompt": clean_prompt, "negative_prompt": neg_prompt, "mode": "turbo8", "width": 1024, "height": 1024, "steps": 8, "cfg": 1.0, "denoise": 1.0, "ref_res": 1024}
                    wf, _, _, _, _ = STATE.build_workflow(body_cfg, seed, [staged_fn], f"clean_{slugify(meta.get('name', 'char'))}")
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
                                raise RuntimeError(comfy_error(entry["status"]))
                            imgs = ((entry.get("outputs") or {}).get("12") or {}).get("images") or []
                            if imgs:
                                info = imgs[0]
                                data = http_bytes(f"{STATE.comfy_url}/view?filename={urllib.parse.quote(info['filename'])}&subfolder={urllib.parse.quote(info.get('subfolder',''))}&type={info.get('type','output')}")
                                clean_fn = f"ref_clean_{int(time.time())}.png"
                                (adir / clean_fn).write_bytes(STATE.maybe_strip_metadata(data))
                                new_refs = [clean_fn] + [r for r in refs if r != clean_fn]
                                meta["refs"] = new_refs
                                save_json(meta_p, meta)
                                STATE.gen["progress"] = 100
                                STATE.gen["text"] = f"Cleaned portrait saved for {meta.get('name', aid)}!"
                            break
                except Exception as exc:
                    STATE.gen["error"] = str(exc)
                    STATE.gen["text"] = f"Clean error: {exc}"
                finally:
                    STATE.gen["active"] = False
                    (INPUT_DIR / staged_fn).unlink(missing_ok=True)

            threading.Thread(target=clean_worker, daemon=True).start()
            return self._send_json({"ok": True, "message": f"Cleaning portrait for {meta.get('name', aid)}..."})
        if p == "/api/library/enqueue_describe":
            cat = (body.get("category") or "").lower()
            aid = plain_name(body.get("id"))
            if cat not in LIBRARY_CATS or not aid:
                return self._send_json({"ok": False, "error": "Invalid asset"}, 400)
            queued = STATE.enqueue_describe(cat, aid, body.get("mode", ""))
            return self._send_json({"ok": True, "queued": queued, "waiting_for_gen": bool(STATE.gen["active"])})
        if p == "/api/library/batch_delete":
            items = body.get("items") or []
            removed = 0
            for it in items:
                cat = str((it or {}).get("category") or "").lower()
                aid = plain_name((it or {}).get("id"))
                target = inside(LIBRARY_DIR, cat, aid) if cat in LIBRARY_CATS and aid else None
                if target and target.is_dir():
                    shutil.rmtree(target, ignore_errors=True)
                    removed += 1
            return self._send_json({"ok": True, "removed": removed})
        if p == "/api/library/delete":
            cat = (body.get("category") or "").lower()
            aid = plain_name(body.get("id"))
            if cat in LIBRARY_CATS and aid:
                shutil.rmtree(LIBRARY_DIR / cat / aid, ignore_errors=True)
            return self._send_json({"ok": True})
        if p == "/api/library/import":
            import io
            data_url = body.get("data_url", "")
            if "," not in data_url:
                return self._send_json({"ok": False, "error": "Invalid zip payload"}, 400)
            try:
                raw = base64.b64decode(data_url.split(",", 1)[1])
            except Exception as exc:
                return self._send_json({"ok": False, "error": f"Could not decode file: {exc}"}, 400)
            try:
                with zipfile.ZipFile(io.BytesIO(raw), "r") as zf:
                    # Group valid entries by (category, orig_asset_id)
                    grouped: dict[tuple[str, str], list[tuple[zipfile.ZipInfo, str]]] = {}
                    for info in zf.infolist():
                        if info.is_dir():
                            continue
                        norm = info.filename.replace("\\", "/").lstrip("/")
                        parts = [pt for pt in norm.split("/") if pt and pt != "."]
                        if any(pt == ".." for pt in parts):
                            continue
                        # Support both library/<cat>/<id>/<file> and <cat>/<id>/<file>
                        if len(parts) >= 4 and parts[0] == "library" and parts[1] in LIBRARY_CATS:
                            cat, aid, rel = parts[1], plain_name(parts[2]), "/".join(parts[3:])
                        elif len(parts) >= 3 and parts[0] in LIBRARY_CATS:
                            cat, aid, rel = parts[0], plain_name(parts[1]), "/".join(parts[2:])
                        else:
                            continue
                        if not aid or not rel or ".." in rel.split("/"):
                            continue
                        grouped.setdefault((cat, aid), []).append((info, rel))
                    if not grouped:
                        return self._send_json({"ok": False, "error": "No valid Lumira library assets found in this .zip"}, 400)
                    max_total = 256 * 1024 * 1024
                    total_bytes = sum(info.file_size for entries in grouped.values() for info, _ in entries)
                    if total_bytes > max_total:
                        return self._send_json({"ok": False, "error": "Archive exceeds maximum uncompressed size (256 MB)"}, 400)
                    imported = 0
                    for (cat, orig_id), entries in grouped.items():
                        target_id = orig_id
                        target_dir = inside(LIBRARY_DIR, cat, target_id)
                        if not target_dir:
                            continue
                        if target_dir.exists():
                            target_id = f"{orig_id}_imp_{int(time.time() * 1000) % 100000}"
                            target_dir = inside(LIBRARY_DIR, cat, target_id)
                            if not target_dir:
                                continue
                        target_dir.mkdir(parents=True, exist_ok=True)
                        base_resolved = target_dir.resolve()
                        for info, rel in entries:
                            dest = (target_dir / rel).resolve()
                            if not dest.is_relative_to(base_resolved):
                                continue
                            dest.parent.mkdir(parents=True, exist_ok=True)
                            dest.write_bytes(zf.read(info))
                        meta_p = target_dir / "meta.json"
                        if meta_p.exists():
                            meta = load_json(meta_p, {})
                            meta["id"] = target_id
                            meta["category"] = cat
                            save_json(meta_p, meta)
                        imported += 1
                    return self._send_json({"ok": True, "imported": imported})
            except zipfile.BadZipFile:
                return self._send_json({"ok": False, "error": "Selected file is not a valid .zip archive"}, 400)
            except Exception as exc:
                return self._send_json({"ok": False, "error": str(exc)}, 500)
        if p == "/api/nuke":
            include_lib = bool(body.get("include_library", False))
            removed = 0
            lib_removed = 0
            out_dir = STATE.output_dir
            if out_dir.exists():
                for fp in list(out_dir.iterdir()):
                    if fp.is_file() and fp.suffix.lower() in IMAGE_EXTS:
                        try:
                            fp.unlink(missing_ok=True)
                            removed += 1
                        except OSError:
                            pass
            # Also clear any stray creation copies inside default OUTPUT_DIR if user switched output_dir
            if OUTPUT_DIR.exists() and OUTPUT_DIR.resolve() != out_dir.resolve():
                for fp in list(OUTPUT_DIR.iterdir()):
                    if fp.is_file() and fp.suffix.lower() in IMAGE_EXTS:
                        try:
                            fp.unlink(missing_ok=True)
                            removed += 1
                        except OSError:
                            pass
            # Clear temporary reference copies in INPUT_DIR
            for fp in list(INPUT_DIR.glob("studio_ref_*")):
                try:
                    fp.unlink(missing_ok=True)
                except OSError:
                    pass
            if include_lib and LIBRARY_DIR.exists():
                for c in LIBRARY_CATS:
                    cdir = LIBRARY_DIR / c
                    if cdir.exists():
                        for sub in list(cdir.iterdir()):
                            if sub.is_dir():
                                shutil.rmtree(sub, ignore_errors=True)
                                lib_removed += 1
            save_json(FAVORITES_FILE, [])
            STATE.gen["last_file"] = None
            STATE.gen["draft_items"] = []
            return self._send_json({"ok": True, "removed": removed, "library_removed": lib_removed})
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
                clean_fn = plain_name(fn)
                fp = STATE.output_dir / clean_fn
                if clean_fn and fp.is_file():
                    try:
                        fp.unlink()
                        removed += 1
                    except OSError:
                        pass
            return self._send_json({"ok": True, "removed": removed})
        if p == "/api/mirror":
            try:
                dest = body.get("path") or plat.pick_folder("Choose a USB stick or folder to copy Lumira to")
            except RuntimeError as exc:
                return self._send_json({"ok": False, "error": str(exc), "can_type": isinstance(exc, plat.NoFolderWindow)})
            if not dest:
                return self._send_json({"ok": False, "cancelled": True})
            target = Path(dest) / "Lumira"
            ok, msg = STATE.mirror_to(target)
            return self._send_json({"ok": ok, "error": "" if ok else msg, "target": str(target)})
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
            engines = [k for k in body.get("engines") or [] if k in engine_setup.SYSTEMS]
            if not STATE.engine_ready():
                engines.insert(0, recommended_engine_key())
            if engines:
                then = (lambda: STATE.start_download(to_dl)) if to_dl else None
                ok, msg = STATE.install_engines(list(dict.fromkeys(engines)), then)
                return self._send_json({"ok": ok, "count": len(to_dl) + 1, "message": msg})
            if not to_dl:
                return self._send_json({"ok": True, "nothing_to_do": True, "message": "Everything selected is already installed!"})
            ok, msg = STATE.start_download(to_dl)
            return self._send_json({"ok": ok, "count": len(to_dl), "message": msg})
        if p == "/api/models/download":
            items = body.get("items") or []
            known = {it["id"]: it for group in load_json(CATALOG_FILE, {}).values() for it in group}
            items = [known.get(it.get("id"), it) for it in items]
            for it in items:
                custom_ok = (it.get("category") in MODEL_CATS and plain_name(it.get("filename"))
                             and str(it.get("url", "")).startswith(("https://", "http://")))
                if it.get("id") not in known and not custom_ok:
                    return self._send_json({"ok": False, "message": "That download is not valid"}, 400)
            ok, msg = STATE.start_download(items)
            return self._send_json({"ok": ok, "message": msg})
        if p == "/api/models/pause":
            STATE.pause_dl.set()
            return self._send_json({"ok": True})
        if p == "/api/models/delete":
            cat, fn = body.get("category", ""), body.get("filename", "")
            if cat == "captioners":
                repo = inside(CAPTION_CACHE / "hub", "models--" + str(fn).replace("/", "--"))
                if repo and repo.is_dir():
                    STATE.unload_captioner()
                    shutil.rmtree(repo)
            elif cat in MODEL_CATS and plain_name(fn):
                if (MODELS_DIR / cat / fn).exists():
                    (MODELS_DIR / cat / fn).unlink()
                else:
                    # Only forget a file that lives on this computer; it is not ours to delete.
                    (STATE.machine.get("in_place") or {}).pop(f"{cat}/{fn}", None)
                    plat.save_machine_settings(ROOT_DIR, STATE.machine)
            return self._send_json({"ok": True})
        if p == "/api/open_folder":
            which = body.get("which", "output")
            target = STATE.output_dir if which == "output" else (MODELS_DIR if which == "models" else LOGS_DIR)
            target.mkdir(parents=True, exist_ok=True)
            try:
                plat.open_with_system(str(target))
            except OSError as exc:
                return self._send_json({"ok": False, "error": f"{target}: {exc}"})
            return self._send_json({"ok": True})
        if p == "/api/pick_output_dir":
            try:
                chosen = body.get("path") or plat.pick_folder("Choose the output folder", STATE.output_dir)
                if not chosen:
                    return self._send_json({"ok": False, "cancelled": True})
                Path(chosen).mkdir(parents=True, exist_ok=True)
                STATE.set_output_dir(chosen)
                save_json(CONFIG_FILE, STATE.cfg)
                STATE.stop_backend()  # it gets the folder when it starts
                return self._send_json({"ok": True, "output_dir": str(STATE.output_dir)})
            except (OSError, RuntimeError) as exc:
                return self._send_json({"ok": False, "error": str(exc), "can_type": isinstance(exc, plat.NoFolderWindow)})
        if p == "/api/cache/clear":
            removed = 0
            for fp in list(INPUT_DIR.glob("studio_ref_*")):
                try:
                    fp.unlink(missing_ok=True)
                    removed += 1
                except Exception:
                    pass
            if CACHE_DIR.exists() and not STATE.dl["active"]:
                for sub in ("hf", "torch", "pip", "uv", "xdg", "triton", "cuda", "matplotlib", "numba"):
                    d = CACHE_DIR / sub
                    if d.exists():
                        shutil.rmtree(d, ignore_errors=True)
                        d.mkdir(parents=True, exist_ok=True)
                        removed += 1
            return self._send_json({"ok": True, "removed": removed})
        if p == "/api/shutdown":
            def do_exit():
                time.sleep(0.4)
                STATE.shutdown()
            threading.Thread(target=do_exit, daemon=True).start()
            return self._send_json({"ok": True})
        self.send_error(404)


class LocalServer(ThreadingHTTPServer):
    # On Windows this option would let two Lumiras share one port.
    allow_reuse_address = os.name != "nt"


def bind_server(start_port: int = UI_PORT):
    for port in range(start_port, start_port + 20):
        try:
            return LocalServer(("127.0.0.1", port), Handler), port
        except OSError as exc:
            error = exc
    raise RuntimeError(f"No free port from {start_port} to {start_port + 19}: {error}")


def open_window():
    old, STATE.window = STATE.window, None
    if old:
        old.close()
    STATE.window = plat.AppWindow(URL_FILE.read_text(encoding="utf-8"), ROOT_DIR)


def watch_window():
    """
    Quits when the window is closed, so ComfyUI never stays behind on the stick.
    A running generation, download or copy is allowed to finish first.
    """
    open_window()
    while True:
        time.sleep(1.0)
        if STATE.window and STATE.window.closed():
            STATE.window.close()
            STATE.closing_at = STATE.closing_at or time.monotonic()
        busy = STATE.gen["active"] or STATE.dl["active"] or STATE.copy["active"]
        if STATE.closing_at and not busy and time.monotonic() - STATE.closing_at > 12:
            STATE.shutdown()


def show_running() -> int:
    """Lumira already runs from this folder: ask it to show its window again."""
    try:
        req = urllib.request.Request(URL_FILE.read_text(encoding="utf-8") + "/api/window", data=b"{}", headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=10):
            return 0
    except (OSError, ValueError):
        return 1


def main():
    if "--show" in sys.argv:
        sys.exit(show_running())
    plat.use_own_certificates()
    srv, port = bind_server(UI_PORT)
    url = f"http://127.0.0.1:{port}"
    URL_FILE.write_text(url, encoding="utf-8")
    if "--launched" in sys.argv:
        plat.when_parent_exits(STATE.shutdown)
    if "--no-open" not in sys.argv:
        threading.Thread(target=watch_window, daemon=True).start()
    print(f"Lumira running at {url}", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        STATE.shutdown()


if __name__ == "__main__":
    main()
