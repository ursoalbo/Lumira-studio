import ctypes
import os
import shutil
import subprocess
from pathlib import Path

CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


class MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.c_ulong),
        ("dwMemoryLoad", ctypes.c_ulong),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


def get_ram_usage():
    if os.name != "nt":
        return None
    stat = MEMORYSTATUSEX()
    stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
    if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
        total_gb = stat.ullTotalPhys / (1024**3)
        used_gb = (stat.ullTotalPhys - stat.ullAvailPhys) / (1024**3)
        return used_gb, total_gb, int(stat.dwMemoryLoad)
    return None


def _find_nvidia_smi():
    sys_path = r"C:\Windows\System32\nvidia-smi.exe"
    return sys_path if os.path.exists(sys_path) else "nvidia-smi"


def get_gpu_usage():
    exe = _find_nvidia_smi()
    try:
        out = subprocess.check_output(
            [
                exe,
                "--query-gpu=memory.used,memory.total,utilization.gpu,temperature.gpu,name,driver_version",
                "--format=csv,noheader,nounits",
            ],
            text=True,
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


def get_free_disk_gb(path: Path) -> float:
    try:
        return shutil.disk_usage(str(path)).free / (1024**3)
    except Exception:
        return -1.0


def check_environment(root_dir: Path, models_dir: Path) -> list[str]:
    """Returns a list of friendly warnings/notices for the first-run banner."""
    notices = []
    gpu = get_gpu_usage()
    if gpu is None:
        notices.append("No NVIDIA GPU detected via nvidia-smi. Install/update NVIDIA drivers on this PC to run generation.")
    else:
        _, total_mib, _, _, name, _ = gpu
        if total_mib < 8000:
            notices.append(f"Detected {name} ({total_mib} MiB VRAM). Smaller resolutions or quantized models are recommended.")

    free_gb = get_free_disk_gb(root_dir)
    if 0 <= free_gb < 20:
        notices.append(f"Low free space on portable drive: {free_gb:.1f} GB free.")

    diff_dir = models_dir / "diffusion_models"
    has_diff = diff_dir.exists() and any(
        p.is_file() and p.suffix.lower() in (".safetensors", ".gguf", ".ckpt") for p in diff_dir.iterdir()
    )
    if not has_diff:
        notices.append("No diffusion model found in models/diffusion_models/. Click 'Models' → 'Download Recommended Bundle'.")

    return notices
