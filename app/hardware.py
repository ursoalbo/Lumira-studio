import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

from platform_support import CREATE_NO_WINDOW, IS_MAC, IS_WINDOWS, apple_chip, is_fat32, ram_bytes

# ComfyUI's current engine is built for CUDA 13, which needs this NVIDIA driver or newer.
MIN_NVIDIA_DRIVER = 580
_gpu_cache = (0.0, None)
_vendor_cache = (0.0, "none")

# Common consumer RDNA2/RDNA3 targets -> ROCm wheel compatibility override.
_HSA_GFX_OVERRIDES = {
    "gfx1031": "10.3.0",  # RX 6700 XT / 6750 XT
    "gfx1032": "10.3.0",  # RX 6600 / 6600 XT / 6650 XT
    "gfx1034": "10.3.0",  # RX 6500 XT / 6400
    "gfx1101": "11.0.0",  # RX 7700 XT / 7800 XT
    "gfx1102": "11.0.0",  # RX 7600 / 7600 XT
}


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


def _find_rocm_smi():
    for path in ("/opt/rocm/bin/rocm-smi", "/usr/bin/rocm-smi"):
        if os.path.exists(path):
            return path
    return shutil.which("rocm-smi")


def _has_linux_amd_drm() -> bool:
    drm = Path("/sys/class/drm")
    if not drm.exists():
        return False
    for vendor_file in drm.glob("card*/device/vendor"):
        try:
            if vendor_file.read_text(encoding="utf-8", errors="ignore").strip().lower() == "0x1002":
                return True
        except OSError:
            continue
    return False


# Known AMD integrated APU gfx targets (skipped when a discrete Radeon card is present).
_AMD_IGPU_TARGETS = {"gfx1035", "gfx1036", "gfx1103", "gfx1150"}


def _query_amd_linux():
    smi = _find_rocm_smi()
    if smi:
        try:
            out = subprocess.check_output(
                [smi, "--showmeminfo", "vram", "--showuse", "--showtemp", "--showproductname", "--json"],
                text=True,
                stdin=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=3,
            ).strip()
            if out:
                data = json.loads(out)
                best = None
                best_idx = 0
                for idx_key in sorted(data.keys()):
                    card = data.get(idx_key)
                    if not isinstance(card, dict):
                        continue
                    total_b = float(card.get("VRAM Total Memory (B)") or 0)
                    used_b = float(card.get("VRAM Total Used Memory (B)") or 0)
                    total_mib = int(round(total_b / (1024**2))) if total_b > 0 else 0
                    used_mib = int(round(used_b / (1024**2))) if used_b > 0 else 0
                    util_raw = str(card.get("GPU use (%)") or "0").replace("%", "").strip()
                    util = int(round(float(util_raw))) if util_raw else 0
                    temp = 0
                    for tk, tv in card.items():
                        if "temperature" in tk.lower() and ("edge" in tk.lower() or "junction" in tk.lower()):
                            try:
                                temp = int(round(float(tv)))
                                break
                            except (TypeError, ValueError):
                                pass
                    name = str(card.get("Card series") or card.get("Card Model") or "AMD Radeon GPU").strip()
                    cand = (used_mib, total_mib, util, temp, name, "ROCm")
                    # Prefer the card with the largest VRAM so a Ryzen iGPU never hides a discrete Radeon.
                    if best is None or cand[1] > best[1]:
                        best = cand
                        m = re.search(r"(\d+)$", str(idx_key))
                        best_idx = int(m.group(1)) if m else 0
                if best is not None:
                    return best
        except Exception:
            pass
    # Sysfs fallback if rocm-smi isn't available yet
    if _has_linux_amd_drm():
        return 0, 0, 0, 0, "AMD Radeon GPU", ""
    return None


def _query_amd_windows():
    try:
        out = subprocess.check_output(
            [
                "powershell", "-NoProfile", "-NonInteractive", "-Command",
                "Get-CimInstance Win32_VideoController | Where-Object { $_.PNPDeviceID -match 'VEN_1002' } | Select-Object -First 1 Name,AdapterRAM,DriverVersion | ConvertTo-Json -Compress",
            ],
            text=True,
            stdin=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=4,
            creationflags=CREATE_NO_WINDOW,
        ).strip()
        if out:
            data = json.loads(out)
            if isinstance(data, list):
                data = data[0] if data else {}
            if isinstance(data, dict) and data.get("Name"):
                ram_b = float(data.get("AdapterRAM") or 0)
                total_mib = int(round(ram_b / (1024**2))) if ram_b > 0 else 0
                return 0, total_mib, 0, 0, str(data["Name"]).strip(), str(data.get("DriverVersion") or "")
    except Exception:
        pass
    return None


def _query_amd():
    if IS_MAC:
        return None
    if IS_WINDOWS:
        return _query_amd_windows()
    return _query_amd_linux()


def amd_gfx_target() -> str:
    """Returns the discrete AMD GPU's gfx target (skipping APUs when a dGPU exists)."""
    if IS_MAC or IS_WINDOWS:
        return ""
    exe = shutil.which("rocminfo") or ("/opt/rocm/bin/rocminfo" if os.path.exists("/opt/rocm/bin/rocminfo") else "")
    if not exe:
        return ""
    try:
        out = subprocess.check_output([exe], text=True, stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=4)
        targets = []
        for line in out.splitlines():
            m = re.search(r"\b(gfx\d{3,4})\b", line)
            if m and m.group(1) != "gfx000" and m.group(1) not in targets:
                targets.append(m.group(1))
        for t in targets:
            if t not in _AMD_IGPU_TARGETS:
                return t
        return targets[0] if targets else ""
    except Exception:
        return ""


def _query_intel_arc():
    if IS_MAC:
        return None
    if IS_WINDOWS:
        try:
            out = subprocess.check_output(
                [
                    "powershell", "-NoProfile", "-NonInteractive", "-Command",
                    "Get-CimInstance Win32_VideoController | Where-Object { $_.PNPDeviceID -match 'VEN_8086' -and $_.Name -match 'Arc' } | Select-Object -First 1 Name,AdapterRAM,DriverVersion | ConvertTo-Json -Compress",
                ],
                text=True, stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=4, creationflags=CREATE_NO_WINDOW,
            ).strip()
            if out:
                data = json.loads(out)
                if isinstance(data, list):
                    data = data[0] if data else {}
                if isinstance(data, dict) and data.get("Name"):
                    ram_b = float(data.get("AdapterRAM") or 0)
                    return 0, int(round(ram_b / (1024**2))) if ram_b > 0 else 0, 0, 0, str(data["Name"]).strip(), str(data.get("DriverVersion") or "")
        except Exception:
            pass
        return None
    # Linux: detect Intel Arc via xpu-smi if present
    smi = shutil.which("xpu-smi")
    if smi:
        try:
            out = subprocess.check_output([smi, "discovery", "--json"], text=True, stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3).strip()
            data = json.loads(out)
            devs = data.get("device_list") or []
            if devs:
                name = str(devs[0].get("device_name") or "Intel Arc GPU").strip()
                return 0, 0, 0, 0, name, "XPU"
        except Exception:
            pass
    return None


def amd_hsa_override() -> str:
    """Maps consumer RDNA2/RDNA3 gfx targets to HSA_OVERRIDE_GFX_VERSION when needed."""
    return _HSA_GFX_OVERRIDES.get(amd_gfx_target(), "")


def amd_discrete_index() -> str:
    """Returns the card index string (e.g. '1') for the largest-VRAM AMD GPU on Linux multi-GPU setups."""
    if IS_MAC or IS_WINDOWS:
        return ""
    smi = _find_rocm_smi()
    if not smi:
        return ""
    try:
        out = subprocess.check_output(
            [smi, "--showmeminfo", "vram", "--json"],
            text=True, stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3,
        ).strip()
        if not out:
            return ""
        data = json.loads(out)
        cards = []
        for k in sorted(data.keys()):
            c = data.get(k)
            if not isinstance(c, dict):
                continue
            total_b = float(c.get("VRAM Total Memory (B)") or 0)
            m = re.search(r"(\d+)$", str(k))
            if m:
                cards.append((int(m.group(1)), total_b))
        if len(cards) > 1:
            best_idx = max(cards, key=lambda x: x[1])[0]
            return str(best_idx)
    except Exception:
        pass
    return ""


def linux_gpu_group_warning() -> str:
    """Warns Linux AMD ROCm users if they are missing the 'render' or 'video' groups."""
    if IS_MAC or IS_WINDOWS:
        return ""
    try:
        import grp
        user_gids = set(os.getgroups()) | {os.getgid()}
        missing = []
        for gname in ("render", "video"):
            try:
                if grp.getgrnam(gname).gr_gid not in user_gids:
                    missing.append(gname)
            except KeyError:
                pass
        if missing:
            return (
                f"AMD ROCm permission notice: your user is not in the {', '.join(missing)} group(s). "
                "Run: sudo usermod -aG render,video $USER  (then log out & back in)."
            )
    except Exception:
        pass
    return ""


def get_gpu_usage():
    """Returns (used_mib, total_mib, util_pct, temp_c, name, driver) cached for 1s."""
    global _gpu_cache, _vendor_cache
    if IS_MAC:
        chip = apple_chip()
        ram = ram_bytes()
        if chip and ram:
            used_mib = int(round(ram[0] / (1024**2)))
            total_mib = int(round(ram[1] / (1024**2)))
            pct = int(round(ram[0] / max(1, ram[1]) * 100))
            return used_mib, total_mib, pct, 0, chip, "MPS"
        return None
    if time.monotonic() - _gpu_cache[0] > 1.0:
        nv = _query_nvidia()
        if nv is not None:
            _gpu_cache = (time.monotonic(), nv)
            _vendor_cache = (time.monotonic(), "nvidia")
        else:
            amd = _query_amd()
            if amd is not None:
                _gpu_cache = (time.monotonic(), amd)
                _vendor_cache = (time.monotonic(), "amd")
            else:
                intel = _query_intel_arc()
                _gpu_cache = (time.monotonic(), intel)
                _vendor_cache = (time.monotonic(), "intel" if intel is not None else "none")
    return _gpu_cache[1]


def gpu_vendor() -> str:
    """Returns 'nvidia', 'amd', 'intel', 'apple', or 'none'."""
    if IS_MAC:
        return "apple" if apple_chip() else "none"
    get_gpu_usage()
    return _vendor_cache[1]


def recommended_engine_key() -> str:
    """Returns the best engine key under engine/ for this machine."""
    if IS_MAC:
        return "macos-arm64"
    if IS_WINDOWS:
        return "windows-x64"
    vendor = gpu_vendor()
    if vendor == "amd":
        return "linux-x64-rocm"
    if vendor == "intel":
        return "linux-x64-xpu"
    return "linux-x64"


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
        return (
            "No supported dedicated GPU was found. Lumira supports NVIDIA (GTX 16+/RTX), "
            "AMD Radeon (ROCm on Linux), and Apple Silicon (M1+). Intel Arc XPU is experimental."
        )
    vendor = gpu_vendor()
    name, driver = gpu[4], gpu[5]
    if vendor == "intel":
        if IS_WINDOWS:
            return f"Detected {name} on Windows. Intel Arc XPU engine support is currently Linux-only (experimental)."
        return ""
    if vendor == "amd":
        if IS_WINDOWS:
            return (
                f"Detected {name} on Windows. Full AMD GPU acceleration currently uses Linux (ROCm) in Phase 1; "
                "Windows AMD support is planned for Phase 2."
            )
        if not _find_rocm_smi():
            return f"Detected {name}, but ROCm does not appear to be installed. Install AMD ROCm drivers and restart Lumira."
        return ""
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
    elif gpu and 0 < gpu[1] < 8000:
        notices.append(f"Detected {gpu[4]} ({gpu[1]} MiB VRAM). Smaller resolutions or quantized models are recommended.")
    if not IS_MAC and not IS_WINDOWS and gpu_vendor() == "amd":
        gw = linux_gpu_group_warning()
        if gw:
            notices.append(gw)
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
