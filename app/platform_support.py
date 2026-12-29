"""
Everything that differs between Windows, Linux and macOS lives here, so the rest
of the app can stay the same on all three. Standard library only.
"""
import ctypes
import functools
import hashlib
import json
import os
import platform
import shutil
import signal
import ssl
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

IS_WINDOWS = os.name == "nt"
IS_MAC = sys.platform == "darwin"
IS_LINUX = sys.platform.startswith("linux")
CREATE_NO_WINDOW = 0x08000000 if IS_WINDOWS else 0


def platform_key() -> str:
    """Name of this system's folder under engine/."""
    if IS_WINDOWS:
        return "windows-x64"
    if IS_MAC:
        return "macos-arm64"
    return "linux-x64"


def find_root(app_dir: Path) -> Path:
    """The Lumira folder. The launcher passes it in; otherwise it is app/'s parent."""
    env = os.environ.get("LUMIRA_ROOT", "").strip()
    return Path(env).resolve() if env else app_dir.parent


def engine_python(root: Path) -> Path:
    """The portable Python that runs ComfyUI. Falls back to the older Install.bat layout."""
    base = root / "engine"
    if IS_WINDOWS:
        new = base / platform_key() / "python" / "python.exe"
        old = base / "ComfyUI" / ".venv" / "Scripts" / "python.exe"
        # The launcher always brings the new Python, but only engine.json says its packages are there too.
        return old if old.exists() and not (base / platform_key() / "engine.json").exists() else new
    return base / platform_key() / "python" / "bin" / "python3.13"


def portable_env(root: Path) -> dict:
    """
    Environment for every child process: all caches and temp files stay in the
    Lumira folder, and any Python set up on this computer is ignored.
    """
    env = os.environ.copy()
    for name in ("PYTHONHOME", "PYTHONPATH", "PYTHONSTARTUP", "PYTHONUSERBASE", "VIRTUAL_ENV", "CONDA_PREFIX",
                 "PIP_CONFIG_FILE", "TRANSFORMERS_CACHE"):
        env.pop(name, None)
    cache = root / "cache"
    tmp = cache / "tmp"
    tmp.mkdir(parents=True, exist_ok=True)
    env.update({
        "PYTHONNOUSERSITE": "1",
        "PYTHONUTF8": "1",
        "LUMIRA_ROOT": str(root),
        "HF_HOME": str(cache / "hf"),
        "HF_HUB_CACHE": str(cache / "hf" / "hub"),
        "HF_HUB_DISABLE_SYMLINKS": "1",
        "HF_HUB_DISABLE_SYMLINKS_WARNING": "1",
        "HF_HUB_DISABLE_TELEMETRY": "1",
        "TORCH_HOME": str(cache / "torch"),
        "XDG_CACHE_HOME": str(cache / "xdg"),
        "XDG_CONFIG_HOME": str(cache / "xdg-config"),
        "XDG_DATA_HOME": str(cache / "xdg-data"),
        "TRITON_CACHE_DIR": str(cache / "triton"),
        "MPLCONFIGDIR": str(cache / "matplotlib"),
        "NUMBA_CACHE_DIR": str(cache / "numba"),
        "PIP_CACHE_DIR": str(cache / "pip"),
        "CUDA_CACHE_PATH": str(cache / "cuda"),
        "TMPDIR": str(tmp),
        "TEMP": str(tmp),
        "TMP": str(tmp),
    })
    if IS_MAC:
        env.setdefault("PYTORCH_ENABLE_MPS_FALLBACK", "1")
        env.setdefault("PYTORCH_MPS_HIGH_WATERMARK_RATIO", "0.0")
    elif not IS_WINDOWS:
        try:
            from hardware import amd_discrete_index, amd_hsa_override
            if "HSA_OVERRIDE_GFX_VERSION" not in env:
                override = amd_hsa_override()
                if override:
                    env["HSA_OVERRIDE_GFX_VERSION"] = override
            if "HIP_VISIBLE_DEVICES" not in env:
                d_idx = amd_discrete_index()
                if d_idx:
                    env["HIP_VISIBLE_DEVICES"] = d_idx
        except Exception:
            pass
    return env


def use_own_certificates():
    """Some Linux systems keep their certificates where our Python does not look. Then ours are used."""
    paths = ssl.get_default_verify_paths()
    if not IS_WINDOWS and not paths.cafile and not (paths.capath and os.listdir(paths.capath)):
        os.environ["SSL_CERT_FILE"] = str(Path(__file__).resolve().parent / "cacert.pem")


def _system_uuid() -> str:
    """The id the system gave this computer. Unlike a host name or MAC address, it stays put."""
    try:
        if IS_WINDOWS:
            import winreg
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Cryptography", 0,
                                winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
                return winreg.QueryValueEx(key, "MachineGuid")[0]
        if IS_MAC:
            out = subprocess.check_output(["/usr/sbin/ioreg", "-rd1", "-c", "IOPlatformExpertDevice"], text=True, timeout=5)
            return out.split('"IOPlatformUUID" = "')[1].split('"')[0]
        return Path("/etc/machine-id").read_text().strip()
    except Exception:
        return ""


def machine_id() -> str:
    """
    A short id for this computer, used to keep its own paths apart on a shared stick.
    It is a hash, so the stick never carries the real id or the computer's name.
    """
    raw = f"lumira|{platform.system()}|{_system_uuid() or platform.node()}"
    return hashlib.sha256(raw.encode("utf-8", "replace")).hexdigest()[:12]


# --- processes -------------------------------------------------------------

_children: list[subprocess.Popen] = []


def popen_group(cmd, **kwargs) -> subprocess.Popen:
    """Starts a child in its own group, so stopping it also stops its own children."""
    if IS_WINDOWS:
        kwargs["creationflags"] = kwargs.get("creationflags", 0) | CREATE_NO_WINDOW
    else:
        kwargs["start_new_session"] = True
    proc = subprocess.Popen([str(c) for c in cmd], **kwargs)
    _children[:] = [p for p in _children if p.poll() is None] + [proc]
    return proc


def when_parent_exits(callback):
    """
    Calls back once whoever started us closes our stdin, which also happens if it crashes.
    The pipe is moved off stdin first. On Windows a waiting read blocks every other look at
    the same pipe, and many libraries look at stdin while they load.
    """
    pipe = os.dup(0)
    null = os.open(os.devnull, os.O_RDONLY)
    os.dup2(null, 0)
    os.close(null)

    def wait():
        try:
            while os.read(pipe, 1024):
                pass
        except OSError:
            pass
        callback()

    threading.Thread(target=wait, daemon=True).start()


def stop_all():
    """Stops everything popen_group started that is still running."""
    for proc in list(_children):
        stop_process(proc)


def stop_process(proc: subprocess.Popen | None, timeout: float = 8.0):
    """Stops a process we started, with everything it started."""
    if proc is None or proc.poll() is not None:
        return
    if IS_WINDOWS:
        subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, creationflags=CREATE_NO_WINDOW)
    else:
        # start_new_session made the child the leader of its own group.
        try:
            os.killpg(proc.pid, signal.SIGTERM)
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        pass


# --- hardware --------------------------------------------------------------

class _MemoryStatusEx(ctypes.Structure):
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


def ram_bytes() -> tuple[int, int] | None:
    """(used, total) in bytes, or None when the system does not say."""
    try:
        if IS_WINDOWS:
            stat = _MemoryStatusEx()
            stat.dwLength = ctypes.sizeof(stat)
            if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
                return None
            return stat.ullTotalPhys - stat.ullAvailPhys, stat.ullTotalPhys
        if IS_LINUX:
            info = {}
            for line in Path("/proc/meminfo").read_text().splitlines():
                key, _, rest = line.partition(":")
                info[key] = int(rest.split()[0]) * 1024
            return info["MemTotal"] - info["MemAvailable"], info["MemTotal"]
        if IS_MAC:
            total = int(subprocess.check_output(["/usr/sbin/sysctl", "-n", "hw.memsize"], text=True, timeout=3))
            out = subprocess.check_output(["/usr/bin/vm_stat"], text=True, timeout=3)
            page = int(out.split("page size of ")[1].split()[0])
            pages = {}
            for line in out.splitlines()[1:]:
                key, _, val = line.partition(":")
                if val.strip().rstrip(".").isdigit():
                    pages[key.strip()] = int(val.strip().rstrip("."))
            free = pages.get("Pages free", 0) + pages.get("Pages inactive", 0) + pages.get("Pages speculative", 0)
            return total - free * page, total
    except Exception:
        return None
    return None


def apple_chip() -> str:
    """'Apple M3 Pro' on Apple Silicon, '' everywhere else."""
    if not IS_MAC or platform.machine() != "arm64":
        return ""
    try:
        return subprocess.check_output(["/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string"], text=True, timeout=3).strip()
    except Exception:
        return "Apple Silicon"


@functools.lru_cache(maxsize=16)
def filesystem_type(path: Path) -> str:
    """Lower-case file system name of the drive holding path, or '' if unknown."""
    try:
        if IS_LINUX:
            target = str(path.resolve())
            best, kind = "", ""
            for line in Path("/proc/self/mounts").read_text().splitlines():
                parts = line.split()
                mount = parts[1].encode().decode("unicode_escape").encode("latin-1", "replace").decode("utf-8", "replace")
                inside = target == mount or target.startswith(mount.rstrip("/") + "/")
                if inside and len(mount) >= len(best):
                    best, kind = mount, parts[2]
            return kind.lower()
        if IS_WINDOWS:
            buf = ctypes.create_unicode_buffer(64)
            drive = os.path.splitdrive(str(path.resolve()))[0] + "\\"
            if ctypes.windll.kernel32.GetVolumeInformationW(ctypes.c_wchar_p(drive), None, 0, None, None, None, buf, 64):
                return buf.value.lower()
            return ""
        if IS_MAC:
            mount = subprocess.check_output(["/bin/df", str(path)], text=True, timeout=5).splitlines()[-1].split("% ")[-1].strip()
            for line in subprocess.check_output(["/sbin/mount"], text=True, timeout=5).splitlines():
                if f" on {mount} (" in line:
                    return line.rsplit("(", 1)[1].split(",")[0].strip(" )").lower()
    except Exception:
        return ""
    return ""


def is_fat32(path: Path) -> bool:
    """FAT32 cannot hold a file over 4 GB, which rules out the main models."""
    return filesystem_type(path) in ("vfat", "msdos", "fat32", "fat")


# --- desktop ---------------------------------------------------------------

def _desktop_env() -> dict:
    """The computer's own settings, for programs that are not part of Lumira."""
    env = os.environ.copy()
    for name in ("TMPDIR", "TEMP", "TMP"):
        host = env.pop(f"LUMIRA_HOST_{name}", None)
        if host:
            env[name] = host
        elif "LUMIRA_LAUNCHER" in env:
            env.pop(name, None)
    return env


def _start_desktop(cmd: list[str]) -> subprocess.Popen:
    """
    Starts a program of this computer, such as its browser. It gets no open file and no
    working folder on the stick, because either would stop the stick from being ejected.
    """
    return subprocess.Popen(cmd, cwd=os.path.expanduser("~") if os.path.isdir(os.path.expanduser("~")) else None, env=_desktop_env(),
                            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            creationflags=CREATE_NO_WINDOW, start_new_session=not IS_WINDOWS)


def open_with_system(target: str):
    """Opens a folder or an address with whatever this computer uses for it."""
    if IS_WINDOWS:
        os.startfile(target)
    else:
        _start_desktop(["/usr/bin/open" if IS_MAC else "xdg-open", target])


class NoFolderWindow(RuntimeError):
    pass


_PICKER = """
import sys, tkinter as tk
from tkinter import filedialog
sys.stdout.reconfigure(encoding="utf-8")
root = tk.Tk(); root.withdraw()
try: root.attributes("-topmost", True)
except tk.TclError: pass
print(filedialog.askdirectory(title=sys.argv[1], initialdir=sys.argv[2] or None) or "")
"""


def pick_folder(title: str, start: Path | None = None) -> str:
    """
    Shows a folder dialog and returns the choice, or '' if it was cancelled.
    It runs in its own process because macOS only allows windows on the main thread.
    """
    res = subprocess.run([sys.executable, "-c", _PICKER, title, str(start or "")], stdin=subprocess.DEVNULL, capture_output=True, text=True,
                         encoding="utf-8", errors="replace", creationflags=CREATE_NO_WINDOW)
    if res.returncode != 0:
        raise NoFolderWindow("No folder window can open here. Type the full path of the folder:")
    return res.stdout.strip()


def _browser_candidates() -> list[str]:
    if IS_WINDOWS:
        roots = [os.environ.get(v, "") for v in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA")]
        tails = [r"Microsoft\Edge\Application\msedge.exe", r"Google\Chrome\Application\chrome.exe",
                 r"BraveSoftware\Brave-Browser\Application\brave.exe"]
        return [os.path.join(r, t) for t in tails for r in roots if r]
    if IS_MAC:
        names = [("Google Chrome", "Google Chrome"), ("Microsoft Edge", "Microsoft Edge"),
                 ("Brave Browser", "Brave Browser"), ("Chromium", "Chromium")]
        return [f"{base}/{app}.app/Contents/MacOS/{exe}" for app, exe in names
                for base in ("/Applications", os.path.expanduser("~/Applications"))]
    names = ("chromium", "chromium-browser", "google-chrome-stable", "google-chrome", "microsoft-edge-stable",
             "microsoft-edge", "brave", "brave-browser")
    return [p for p in (shutil.which(n) for n in names) if p]


class AppWindow:
    """
    Lumira in its own browser window, with its own profile. On Windows the profile is in the
    Lumira folder. Elsewhere browsers need links in it, which exFAT does not have, so it goes
    in the computer's temp folder and is deleted when Lumira quits.
    """

    def __init__(self, url: str, root: Path):
        self.proc, self.temp = None, None
        exe = next((e for e in _browser_candidates() if os.path.exists(e)), None)
        if exe:
            if IS_WINDOWS:
                profile = root / "cache" / "browser"
                profile.mkdir(parents=True, exist_ok=True)
            else:
                host = _desktop_env()
                self.temp = profile = Path(tempfile.mkdtemp(prefix="lumira-", dir=host.get("XDG_RUNTIME_DIR") or host.get("TMPDIR") or "/tmp"))
            try:
                self.proc = _start_desktop([exe, f"--app={url}", "--window-size=1440,900", f"--user-data-dir={profile}", "--no-first-run",
                                            "--no-default-browser-check", "--disable-sync", "--disable-background-networking"])
                _children.append(self.proc)
                self.proc.wait(timeout=4)
            except subprocess.TimeoutExpired:
                return  # still open, as it should be
            except OSError:
                pass
            if self.proc and self.proc.returncode == 0:
                self.proc = None  # handed over to another process; the page itself says when it closes
                return
        self.close()
        open_with_system(url)

    def closed(self) -> bool:
        return self.proc is not None and self.proc.poll() is not None

    def close(self):
        if self.proc:
            stop_process(self.proc)
        self.proc = None
        if self.temp:
            for _ in range(10):
                shutil.rmtree(self.temp, ignore_errors=True)
                if not self.temp.exists():
                    break
                time.sleep(0.2)
            self.temp = None


# --- copying the whole folder ----------------------------------------------

def mirror_folder(src: Path, dest: Path, progress=None, cancelled=None):
    """
    Copies new and changed files from src to dest. Links are copied as real files,
    because exFAT sticks have none. Nothing in dest is deleted.
    """
    dest_real = dest.resolve()
    if dest_real == src.resolve() or src.resolve() in dest_real.parents:
        raise RuntimeError("Choose a folder outside the Lumira folder.")
    jobs, total = [], 0
    for base, dirs, files in os.walk(src, followlinks=True):
        here = Path(base).relative_to(src)
        # Logs hold a file Windows keeps locked while Lumira runs; none of these are worth copying.
        dirs[:] = [d for d in dirs if d != "__pycache__" and (here / d).as_posix() not in ("logs", "cache/tmp", "cache/browser")]
        for name in files:
            if name.startswith("._") or name.endswith(".part"):
                continue
            path = Path(base) / name
            try:
                info = path.stat()
            except OSError:
                continue
            target = dest / path.relative_to(src)
            try:
                have = target.stat()
                # FAT and exFAT round times to 2 seconds.
                if have.st_size == info.st_size and have.st_mtime >= info.st_mtime - 2:
                    continue
            except OSError:
                pass
            jobs.append((path, target, info.st_size))
            total += info.st_size
    dest.mkdir(parents=True, exist_ok=True)
    if is_fat32(dest) and any(size >= 4 * 1024**3 - 1 for _, _, size in jobs):
        raise RuntimeError("This drive is FAT32, which cannot hold files over 4 GB. Format it as exFAT and try again.")
    free = shutil.disk_usage(str(dest)).free
    if total > free:
        raise RuntimeError(f"Not enough space: {total / 1024**3:.1f} GB needed, {free / 1024**3:.1f} GB free.")
    done, last = 0, 0.0
    for path, target, size in jobs:
        target.parent.mkdir(parents=True, exist_ok=True)
        part = target.with_name(target.name + ".part")
        try:
            fin = path.open("rb")
        except FileNotFoundError:
            continue  # a temporary file that is gone by now
        with fin, part.open("wb") as fout:
            while chunk := fin.read(4 * 1024 * 1024):
                if cancelled and cancelled():
                    fout.close()
                    part.unlink(missing_ok=True)
                    return False
                fout.write(chunk)
                done += len(chunk)
                if progress and time.monotonic() - last > 0.3:
                    last = time.monotonic()
                    progress(done, total, path.name)
        shutil.copystat(path, part)
        os.replace(part, target)
    if progress:
        progress(total, total, "")
    return True


def copy_launchers(root: Path, target: Path):
    """Copies the files you double-click, which usually sit next to the Lumira folder."""
    own = Path(os.environ.get("LUMIRA_LAUNCHER") or root)
    found = {p for p in root.parent.glob("Lumira*") if p.suffix in (".exe", ".AppImage", ".run", ".app")}
    if own.exists() and own != root and root not in own.parents:
        found.add(own)
    for src in found:
        dest = target.parent / src.name
        if src.is_dir():
            shutil.copytree(src, dest, dirs_exist_ok=True)
        elif not dest.exists() or dest.stat().st_size != src.stat().st_size or dest.stat().st_mtime < src.stat().st_mtime - 2:
            shutil.copy2(src, dest)


# --- settings that belong to one computer ----------------------------------

def load_machine_settings(root: Path) -> dict:
    path = root / "settings" / "computers" / f"{machine_id()}.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_machine_settings(root: Path, data: dict):
    path = root / "settings" / "computers" / f"{machine_id()}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_suffix(".tmp")
    part.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(part, path)
