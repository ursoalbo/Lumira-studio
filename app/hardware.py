import os
import shutil
import subprocess
import time
from pathlib import Path

from platform_support import CREATE_NO_WINDOW, IS_MAC, apple_chip, is_fat32, ram_bytes

# ComfyUI's current engine is built for CUDA 13, which needs this NVIDIA driver or newer.
MIN_NVIDIA_DRIVER = 580
_gpu_cache = (0.0, None)


def get_ram_usage():
    ram = ram_bytes()
    if not ram:
        return None
    used, total = ram
    return used / (1024**3), total / (1024**3), int(used / total * 100)


def _find_nvidia_smi():
    for path in (r"C:\Windows\System32\nvidia-smi.exe", "/usr/bin/nvidia-smi"):
        if os.path.exists(path):
            return path
    return "nvidia-smi"


def get_gpu_usage():
    """nvidia-smi's answer, kept for a second because the page asks often."""
    global _gpu_cache
    if IS_MAC:
        return None
    if time.monotonic() - _gpu_cache[0] > 1.0:
        _gpu_cache = (time.monotonic(), _query_nvidia())
    return _gpu_cache[1]


def _query_nvidia():
    exe = _find_nvidia_smi()
    try:
        out = subprocess.check_output(
            [
                exe,
                "--query-gpu=memory.used,memory.total,utilization.gpu,temperature.gpu,name,driver_version",
                "--format=csv,noheader,nounits",
            ],
            text=True,
            stdin=subprocess.DEVNULL,
            timeout=3,
            creationflags=CREATE_NO_WINDOW,
        ).strip()
        if not out:
            return None
        parts = [p.strip() for p in out.splitlines()[0].split(",")]
        if len(parts) >= 4:
            used = int(round(float(parts[0])))
            total = int(round(float(parts[1])))
            util = int(round(float(parts[2])))
            temp = int(round(float(parts[3])))
            name = parts[4] if len(parts) >= 5 else "NVIDIA GPU"
            driver = parts[5] if len(parts) >= 6 else ""
            return used, total, util, temp, name, driver
    except Exception:
        return None
    return None


def gpu_problem() -> str:
    """Why this computer cannot generate images, in plain words, or '' if it can."""
    if IS_MAC:
        return "" if apple_chip() else "Lumira needs a Mac with Apple Silicon (M1 or newer)."
    gpu = get_gpu_usage()
    if gpu is None:
        return "No NVIDIA graphics card was found. Lumira needs one, with its driver installed on this computer."
    name, driver = gpu[4], gpu[5]
    if "GTX 10" in name or "GTX 9" in name:
        return f"{name} is too old for this version of Lumira. It needs a GTX 16 or RTX card."
    major = driver.split(".")[0]
    if major.isdigit() and int(major) < MIN_NVIDIA_DRIVER:
        return f"The NVIDIA driver on this computer is {driver}. Lumira needs {MIN_NVIDIA_DRIVER} or newer: update it and try again."
    return ""


def get_free_disk_gb(path: Path) -> float:
    try:
        return shutil.disk_usage(str(path)).free / (1024**3)
    except Exception:
        return -1.0


def check_environment(root_dir: Path, models_dir: Path) -> list[str]:
    """Returns a list of friendly warnings/notices for the first-run banner."""
    notices = []
    problem = gpu_problem()
    gpu = get_gpu_usage()
    if problem:
        notices.append(problem)
    elif gpu and gpu[1] < 8000:
        notices.append(f"Detected {gpu[4]} ({gpu[1]} MiB VRAM). Smaller resolutions or quantized models are recommended.")
    if is_fat32(root_dir):
        notices.append("This drive is FAT32, which cannot hold the main models. Format it as exFAT.")

    free_gb = get_free_disk_gb(root_dir)
    if 0 <= free_gb < 20:
        notices.append(f"Low free space on portable drive: {free_gb:.1f} GB free.")

    diff_dir = models_dir / "diffusion_models"
    has_diff = diff_dir.exists() and any(
        p.is_file() and not p.name.startswith("._") and p.suffix.lower() in (".safetensors", ".gguf", ".ckpt") for p in diff_dir.iterdir()
    )
    if not has_diff:
        notices.append("No diffusion model found in models/diffusion_models/. Click 'Models' → 'Download Recommended Bundle'.")

    return notices
