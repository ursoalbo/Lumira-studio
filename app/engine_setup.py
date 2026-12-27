"""
Installs the engine (Python packages and ComfyUI) into the Lumira folder.

Nothing is installed on the computer itself. Every download is pinned by SHA-256.
It can also prepare the stick for the other two systems: all packages are ready-made,
so Linux can fetch the Windows and macOS ones, and the other way round.
Standard library only.
"""
import hashlib
import json
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import time
from pathlib import Path
from urllib.request import Request, urlopen

import platform_support as plat

APP_DIR = Path(__file__).resolve().parent
LOCK_DIR = APP_DIR / "locks"
COMFY_VERSION = "0.50.0"
COMFY = ("https://github.com/Comfy-Org/ComfyUI/archive/refs/tags/v0.50.0.tar.gz",
         "c191c43fdf60f40005f546c9a7c4e140a576fc6e655269049ab58264eaba80cb")
_PY = "https://github.com/astral-sh/python-build-standalone/releases/download/20261215/cpython-3.13.18%2B20261215-{}-install_only_stripped.tar.gz"

SYSTEMS = {
    "windows-x64": {
        "label": "Windows",
        "python": (_PY.format("x86_64-pc-windows-msvc"), "8eeb270d51cc9cd544cb6c314719f170b251859b61016ec7915494d016ef5932"),
        "wheels": ["win_amd64"],
        "exe": "python/python.exe", "site": "python/Lib/site-packages",
    },
    "linux-x64": {
        "label": "Linux (NVIDIA CUDA)",
        "python": (_PY.format("x86_64-unknown-linux-gnu"), "ff74eb4cbfedf13968cb04545b4626bbcd1c05bf976f7dbaa625cb5143ef44b7"),
        "wheels": [*(f"manylinux_2_{n}_x86_64" for n in range(28, 4, -1)), "manylinux2014_x86_64", "manylinux2010_x86_64",
                   "manylinux1_x86_64", "linux_x86_64"],
        "exe": "python/bin/python3.13", "site": "python/lib/python3.13/site-packages",
    },
    "linux-x64-rocm": {
        "label": "Linux (AMD ROCm)",
        "python": (_PY.format("x86_64-unknown-linux-gnu"), "ff74eb4cbfedf13968cb04545b4626bbcd1c05bf976f7dbaa625cb5143ef44b7"),
        "wheels": [*(f"manylinux_2_{n}_x86_64" for n in range(28, 4, -1)), "manylinux2014_x86_64", "manylinux2010_x86_64",
                   "manylinux1_x86_64", "linux_x86_64"],
        "exe": "python/bin/python3.13", "site": "python/lib/python3.13/site-packages",
    },
    "linux-x64-xpu": {
        "label": "Linux (Intel Arc XPU, experimental)",
        "python": (_PY.format("x86_64-unknown-linux-gnu"), "ff74eb4cbfedf13968cb04545b4626bbcd1c05bf976f7dbaa625cb5143ef44b7"),
        "wheels": [*(f"manylinux_2_{n}_x86_64" for n in range(28, 4, -1)), "manylinux2014_x86_64", "manylinux2010_x86_64",
                   "manylinux1_x86_64", "linux_x86_64"],
        "exe": "python/bin/python3.13", "site": "python/lib/python3.13/site-packages",
    },
    "macos-arm64": {
        "label": "macOS",
        "python": (_PY.format("aarch64-apple-darwin"), "d48c41b0e03bb060c3a87e18b00e4b1947671fb0286fa6c9066e1637f40c82c8"),
        "wheels": ["macosx_14_0_arm64"],
        "exe": "python/bin/python3.13", "site": "python/lib/python3.13/site-packages",
    },
}
# Room for the engine, the download cache and exFAT's rounding up of small files.
NEEDED_GB = {"windows-x64": 11, "linux-x64": 15, "linux-x64-rocm": 16, "linux-x64-xpu": 14, "macos-arm64": 5}


class Cancelled(Exception):
    pass


def _lock_id(key: str) -> str:
    lock_path = LOCK_DIR / f"{key}.lock"
    if not lock_path.exists():
        return ""
    lines = lock_path.read_text(encoding="utf-8").splitlines()
    return hashlib.sha256("\n".join(ln for ln in lines if not ln.lstrip().startswith("#")).encode()).hexdigest()[:16]


def is_installed(root: Path, key: str) -> bool:
    lid = _lock_id(key)
    if not lid:
        return False
    base = root / "engine" / key
    try:
        info = json.loads((base / "engine.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return (info.get("lock") == lid and (base / SYSTEMS[key]["exe"]).exists() and comfy_ready(root))


def comfy_ready(root: Path) -> bool:
    try:
        return (root / "engine" / "ComfyUI" / ".lumira-version").read_text().strip() == COMFY_VERSION
    except OSError:
        return False


def status(root: Path, active_key: str = "") -> dict:
    cur = active_key or plat.platform_key()
    return {key: {"label": s["label"], "installed": is_installed(root, key), "this_system": key == cur, "lock_ready": bool(_lock_id(key))}
            for key, s in SYSTEMS.items()}


def _download(url: str, sha: str, dest: Path, say, cancelled):
    if dest.exists() and _sha(dest) == sha:
        return
    part = dest.with_name(dest.name + ".part")
    for attempt in range(3):
        digest, done = hashlib.sha256(), 0
        try:
            with urlopen(Request(url, headers={"User-Agent": "Lumira-Studio-Portable/1.0"}), timeout=45) as resp, part.open("wb") as f:
                cl = resp.headers.get("Content-Length")
                total = int(cl) if cl and cl.isdigit() else 0
                t0 = time.perf_counter()
                while chunk := resp.read(1024 * 1024):
                    if cancelled():
                        raise Cancelled
                    f.write(chunk)
                    digest.update(chunk)
                    done += len(chunk)
                    spd = done / max(0.001, time.perf_counter() - t0) / (1024 * 1024)
                    if total > 0:
                        say(f"Downloading {dest.name} • {done / 1024**2:.0f}/{total / 1024**2:.0f} MB ({done / total * 100:.1f}%) • {spd:.1f} MB/s")
                    else:
                        say(f"Downloading {dest.name} • {done / 1024**2:.0f} MB • {spd:.1f} MB/s")
            if digest.hexdigest() != sha:
                raise RuntimeError(f"{dest.name} arrived damaged.")
            os.replace(part, dest)
            return
        except Cancelled:
            part.unlink(missing_ok=True)
            raise
        except Exception:
            part.unlink(missing_ok=True)
            if attempt == 2:
                raise
            time.sleep(3 * (attempt + 1))


def _sha(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(4 * 1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def wanted_python_file(rel: str) -> bool:
    """Leaves out manuals, C headers and demos. The launcher's own copy uses the same list."""
    return not rel.startswith(("share/", "include/", "lib/pkgconfig/", "lib/python3.13/idlelib/", "lib/python3.13/turtledemo/",
                               "Lib/idlelib/", "Lib/turtledemo/", "libs/"))


def _untar(archive: Path, dest: Path, cancelled, wanted=lambda rel: True):
    """
    Unpacks without the archive's top folder. Links are left out: exFAT has none, and in
    these archives they are only short names for files that are there anyway.
    """
    with tarfile.open(archive, "r:gz") as tar:
        for m in tar:
            if cancelled():
                raise Cancelled
            parts = Path(m.name).parts[1:]
            if not parts or not m.isfile() or ".." in parts or not wanted("/".join(parts)):
                continue
            target = dest.joinpath(*parts)
            target.parent.mkdir(parents=True, exist_ok=True)
            with tar.extractfile(m) as src, target.open("wb") as out:
                shutil.copyfileobj(src, out, 1024 * 1024)
            if m.mode & 0o111 and os.name != "nt":
                target.chmod(target.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def _ensure_python(root: Path, key: str, dl: Path, say, cancelled) -> Path:
    spec, base = SYSTEMS[key], root / "engine" / key
    python = base / spec["exe"]
    url, sha = spec["python"]
    stamp = base / "python" / ".lumira-python"
    if not python.exists() or not stamp.exists() or stamp.read_text().strip() != sha:
        if python.exists() and Path(sys.executable).resolve() == python.resolve():
            raise RuntimeError("The file you opened Lumira with is older than the rest of Lumira on this drive. Download the newest one and open that.")
        archive = dl / f"python-{key}.tar.gz"
        _download(url, sha, archive, say, cancelled)
        fresh = base / "python.new"
        shutil.rmtree(fresh, ignore_errors=True)
        _untar(archive, fresh, cancelled, wanted_python_file)
        (fresh / ".lumira-python").write_text(sha)
        shutil.rmtree(base / "python", ignore_errors=True)
        os.replace(fresh, base / "python")
    return python


def _trim(site: Path):
    """Drops files only needed to compile add-ons. On exFAT, small files waste a lot of space."""
    shutil.rmtree(site / "torch" / "include", ignore_errors=True)
    lib = site / "torch" / "lib"
    if lib.is_dir():
        for f in lib.iterdir():
            if f.suffix in (".a", ".lib"):
                f.unlink()


def _keep_additions(old: Path, new: Path):
    """Add-ons and models the user put into ComfyUI itself move along to its new version."""
    for part in ("custom_nodes", "models"):
        for base, dirs, files in os.walk(old / part):
            here = Path(base).relative_to(old)
            for name in list(dirs):
                if not (new / here / name).exists():
                    os.replace(old / here / name, new / here / name)
                    dirs.remove(name)
            for name in files:
                if not (new / here / name).exists():
                    os.replace(old / here / name, new / here / name)


def _remove(folder: Path):
    """Deletes a folder, including the read-only files Git leaves in add-ons on Windows."""
    def writable(func, path, _):
        os.chmod(path, stat.S_IWRITE)
        func(path)

    if folder.exists():
        shutil.rmtree(folder, onexc=writable) if sys.version_info >= (3, 12) else shutil.rmtree(folder, onerror=writable)


def install(root: Path, key: str, say=lambda text, pct=None: None, cancelled=lambda: False):
    """Installs or repairs the engine for one system. Safe to run again after an interruption."""
    spec = SYSTEMS[key]
    here = key == plat.platform_key()
    base = root / "engine" / key
    python = base / spec["exe"]
    dl = root / "cache" / "downloads"
    dl.mkdir(parents=True, exist_ok=True)
    if plat.is_fat32(root):
        raise RuntimeError("This drive is FAT32, which cannot hold the main models. Format it as exFAT and try again.")
    free = shutil.disk_usage(str(root)).free / 1024**3
    if not (base / spec["site"] / "torch").exists() and free < NEEDED_GB[key]:
        raise RuntimeError(f"The engine needs about {NEEDED_GB[key]} GB free while installing. This drive has {free:.0f} GB.")
    (base / "engine.json").unlink(missing_ok=True)

    say("Getting ComfyUI...", 2)
    comfy, old = root / "engine" / "ComfyUI", root / "engine" / "ComfyUI.old"
    if old.exists() and not comfy.exists():
        os.replace(old, comfy)  # an earlier update was cut off between the two renames
    if not comfy_ready(root):
        archive = dl / f"ComfyUI-{COMFY_VERSION}.tar.gz"
        _download(*COMFY, archive, say, cancelled)
        fresh = root / "engine" / "ComfyUI.new"
        _remove(fresh)
        _untar(archive, fresh, cancelled)
        (fresh / ".lumira-version").write_text(COMFY_VERSION)
        if comfy.exists():
            _remove(old)
            os.replace(comfy, old)
        os.replace(fresh, comfy)
    if old.exists():
        _keep_additions(old, comfy)
        _remove(old)

    say("Getting Python...", 6)
    python = _ensure_python(root, key, dl, say, cancelled)
    # pip comes with Python and works on exFAT. (uv does not: its cache needs links on Linux and macOS.)
    pip = python if here else _ensure_python(root, plat.platform_key(), dl, say, cancelled)
    lock = LOCK_DIR / f"{key}.lock"
    total = len(re.findall(r"^[A-Za-z0-9_.-]+==", lock.read_text(encoding="utf-8"), re.M))
    # Everything is reinstalled, so a run that was cut off halfway gets repaired.
    cmd = [pip, "-s", "-m", "pip", "--isolated", "--disable-pip-version-check", "--no-input", "install", "--require-hashes", "--no-deps",
           "--only-binary", ":all:", "--no-compile", "--no-warn-script-location", "--progress-bar", "off", "--retries", "8",
           "--timeout", "60", "--cache-dir", root / "cache" / "pip", "-r", lock]
    site = base / spec["site"]
    if here:
        cmd += ["--force-reinstall"]
    else:
        cmd += ["--upgrade", "--target", site, "--python-version", "3.13", "--implementation", "cp"]
        for tag in spec["wheels"]:
            cmd += ["--platform", tag]
    env = plat.portable_env(root)
    env["PATH"] = str(pip.parent)  # pip needs no other program, and must not run any it finds here
    env["PIP_CONFIG_FILE"] = os.devnull  # this computer's own pip settings do not apply
    log_path = root / "logs" / "engine-setup.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)
    cache = root / "cache" / "pip"
    say(f"Downloading {total} packages (several GB)...", 10)
    with log_path.open("w", encoding="utf-8", errors="replace") as log:
        proc = plat.popen_group(cmd, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT)
        started, seen = time.monotonic(), 0.0
        while proc.poll() is None:
            time.sleep(0.5)
            if cancelled():
                plat.stop_process(proc)
                raise Cancelled
            if time.monotonic() - seen > 5:
                seen = time.monotonic()
                text = log_path.read_text(encoding="utf-8", errors="replace")
                fetched = text.count("Collecting ")
                mins = (time.monotonic() - started) / 60
                if "Installing collected packages" in text:
                    done = sum(1 for _ in site.glob("*.dist-info")) if here else 0
                    count = f" • {min(done, total)} of {total}" if here else ""
                    say(f"Unpacking packages{count} • {mins:.0f} min", 60 + 35 * min(done, total) / total)
                else:
                    say(f"Downloading package {fetched} of {total} • {_folder_gb(cache):.1f} GB so far • {mins:.0f} min", 10 + 50 * fetched / total)
    if proc.returncode != 0:
        lines = [ln for ln in log_path.read_text(encoding="utf-8", errors="replace").splitlines() if "ERROR" in ln]
        raise RuntimeError("The engine could not be installed. " + (" ".join(lines[-3:])[-500:] or f"See {log_path}"))

    say("Finishing...", 96)
    if not here and key == "windows-x64":
        # Windows looks for the Visual C++ files next to python.exe.
        for dll in site.glob("*.dll"):
            os.replace(dll, base / "python" / dll.name)
    _trim(site)
    part = base / "engine.json.part"
    part.write_text(json.dumps({"lock": _lock_id(key), "comfyui": COMFY_VERSION, "installed_on": platform.system()}), encoding="utf-8")
    os.replace(part, base / "engine.json")
    shutil.rmtree(cache, ignore_errors=True)
    shutil.rmtree(dl, ignore_errors=True)
    say(f"The {spec['label']} engine is ready.", 100)


def _folder_gb(path: Path) -> float:
    total = 0
    for base, _, files in os.walk(path):
        for name in files:
            try:
                total += os.path.getsize(os.path.join(base, name))
            except OSError:
                pass
    return total / 1024**3


if __name__ == "__main__":
    import argparse

    ap = argparse.ArgumentParser(description="Install Lumira's engine into its own folder")
    ap.add_argument("systems", nargs="*", help=f"any of {', '.join(SYSTEMS)}; default: this system")
    args = ap.parse_args()
    plat.use_own_certificates()
    for name in args.systems or [plat.platform_key()]:
        install(plat.find_root(APP_DIR), name, lambda text, pct=None: print(text, flush=True))
