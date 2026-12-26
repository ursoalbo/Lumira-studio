"""
Looks for the models Lumira can use in the places other AI apps keep them on this
computer. A file only counts when its exact size and SHA-256 match the catalog, so a
renamed copy is found and a different file with the same name is not.
Everything happens on this computer; nothing is sent anywhere.
"""
import hashlib
import os
import re
import string
import time
from pathlib import Path

from platform_support import IS_LINUX, IS_MAC, IS_WINDOWS

MODEL_EXTS = {".safetensors", ".gguf", ".ckpt", ".pt", ".pth", ".sft", ""}
APP_NAMES = re.compile(
    r"^(comfyui.*|stable-diffusion-webui.*|sd-webui.*|webui.*forge.*|forge.*|automatic1111.*|stabilitymatrix.*|"
    r"stability matrix.*|fooocus.*|swarmui.*|invokeai.*|sd\.next.*|pinokio.*|lm-studio.*|lm studio.*|lumira.*|ai-models.*|"
    r"models|ai|sd)$", re.I)
SKIP_DIRS = {"node_modules", ".git", "__pycache__", "site-packages", "$recycle.bin", "system volume information",
             "windows", "library", "proc", "sys", ".trash", ".trashes", "venv", ".venv", ".cache", ".local"}


def _drives() -> list[Path]:
    if IS_WINDOWS:
        import ctypes
        mask = ctypes.windll.kernel32.GetLogicalDrives()
        # 2 = removable, 3 = fixed. Network and optical drives are skipped: they can hang.
        return [Path(f"{c}:\\") for i, c in enumerate(string.ascii_uppercase)
                if mask >> i & 1 and ctypes.windll.kernel32.GetDriveTypeW(f"{c}:\\") in (2, 3)]
    bases = [Path("/Volumes")] if IS_MAC else [Path("/mnt"), Path("/media"), Path("/run/media") / os.environ.get("USER", ""),
                                               Path("/media") / os.environ.get("USER", "")]
    found = []
    for base in bases:
        try:
            found += [p for p in base.iterdir() if p.is_dir()]
        except OSError:
            pass
    return found


def _known_places(home: Path) -> list[tuple[str, Path]]:
    env = os.environ.get
    hf = env("LUMIRA_HOST_HF_HUB_CACHE") or (os.path.join(env("LUMIRA_HOST_HF_HOME"), "hub") if env("LUMIRA_HOST_HF_HOME") else "")
    places = [
        ("Hugging Face", Path(hf) if hf else home / ".cache/huggingface/hub"),
        ("ComfyUI", home / "ComfyUI/models"),
        ("ComfyUI", home / "Documents/ComfyUI/models"),
        ("LM Studio", home / ".lmstudio/models"),
        ("LM Studio", home / ".cache/lm-studio/models"),
        ("Stability Matrix", home / "StabilityMatrix"),
        ("InvokeAI", home / "invokeai/models"),
        ("Pinokio", home / "pinokio"),
    ]
    if IS_WINDOWS:
        for var in ("APPDATA", "LOCALAPPDATA"):
            if env(var):
                places += [("Stability Matrix", Path(env(var)) / "StabilityMatrix"),
                           ("ComfyUI", Path(env(var)) / "Programs/ComfyUI/resources/ComfyUI/models")]
    elif IS_LINUX:
        places.append(("Stability Matrix", home / ".local/share/StabilityMatrix"))
    elif IS_MAC:
        places.append(("Stability Matrix", home / "Library/Application Support/StabilityMatrix"))
    return places


def _discover(start: Path, depth: int, deadline: float) -> list[tuple[str, Path]]:
    """Folders named like a known AI app, up to `depth` levels below start."""
    found, level = [], [start]
    for _ in range(depth):
        nxt = []
        for folder in level:
            if time.monotonic() > deadline:
                return found
            try:
                entries = [e for e in os.scandir(folder) if e.is_dir(follow_symlinks=False)]
            except OSError:
                continue
            for e in entries:
                if e.name.lower() in SKIP_DIRS or e.name.startswith("."):
                    continue
                if APP_NAMES.match(e.name):
                    found.append((e.name, Path(e.path)))
                else:
                    nxt.append(Path(e.path))
        level = nxt
    return found


def _extra_paths(folder: Path) -> list[Path]:
    """Model folders a ComfyUI install points to in its extra_model_paths.yaml."""
    out = []
    for name in ("extra_model_paths.yaml", "../extra_model_paths.yaml"):
        try:
            text = (folder / name).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for m in re.finditer(r"^\s*base_path:\s*(.+?)\s*$", text, re.M):
            value = m.group(1).strip("'\"")
            if os.path.isabs(os.path.expanduser(value)):
                out.append(Path(os.path.expanduser(value)))
    return out


def scan_places(extra: list[str], home: Path | None = None, drives: list[Path] | None = None) -> list[tuple[str, Path]]:
    home = home or Path.home()
    deadline = time.monotonic() + 20
    places = [("Your folder", Path(p)) for p in extra] + _known_places(home) + _discover(home, 3, deadline)
    for drive in (_drives() if drives is None else drives):
        places += _discover(drive, 2, deadline)
    for label, path in list(places):
        places += [(label, p) for p in _extra_paths(path)]
    out, seen = [], []
    for label, path in places:
        try:
            real = path.resolve(strict=True)
        except OSError:
            continue
        if any(real == s or s in real.parents for s in seen):
            continue
        seen.append(real)
        out.append((label, real))
    return out


def sha256_of(path: Path, on_bytes=None, stop=None) -> str:
    # The Hugging Face cache names each large file after its own SHA-256.
    real = path.resolve()
    if re.fullmatch(r"[0-9a-f]{64}", real.name) and real.parent.name == "blobs":
        return real.name
    digest = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(8 * 1024 * 1024):
            if stop and stop():
                return ""
            digest.update(chunk)
            if on_bytes:
                on_bytes(len(chunk))
    return digest.hexdigest()


def scan(catalog: dict, root: Path, extra: list[str] = (), progress=None, stop=None, home: Path | None = None,
         drives: list[Path] | None = None) -> list[dict]:
    """
    Returns one entry per catalog model found outside the Lumira folder:
    {id, name, category, filename, size_bytes, path, source, repo}
    """
    say = progress or (lambda text: None)
    stop = stop or (lambda: False)
    by_size: dict[int, list[dict]] = {}
    repos: dict[str, dict] = {}
    for items in catalog.values():
        for it in items:
            if it.get("category") == "captioners":
                repos["models--" + it["filename"].replace("/", "--")] = it
            elif it.get("size_bytes") and it.get("sha256"):
                by_size.setdefault(int(it["size_bytes"]), []).append(it)

    root = root.resolve()
    found: dict[str, dict] = {}
    candidates, visited = [], set()
    for label, place in scan_places(list(extra), home, drives):
        say(f"Looking in {label}: {place}")
        for base, dirs, files in os.walk(place):
            if stop():
                return []
            here = Path(base)
            if here == root or root in here.parents:
                dirs[:] = []
                continue
            # "snapshots" holds the readable names; "blobs" repeats the same files without them.
            dirs[:] = [d for d in dirs if d.lower() not in SKIP_DIRS and d != "blobs"]
            if here.name in repos and (here / "snapshots").is_dir():
                it = repos[here.name]
                if it["id"] not in found and _repo_complete(here):
                    found[it["id"]] = _entry(it, here, label, repo=True)
                dirs[:] = []
                continue
            for name in files:
                if name.startswith("._") or os.path.splitext(name)[1].lower() not in MODEL_EXTS:
                    continue
                path = here / name
                try:
                    size = path.stat().st_size
                    real = path.resolve()
                except OSError:
                    continue
                if size in by_size and real not in visited:
                    visited.add(real)
                    candidates.append((path, size, label))

    total = sum(size for _, size, _ in candidates) or 1
    done = 0
    for path, size, label in candidates:
        if all(it["id"] in found for it in by_size[size]):
            continue

        def on_bytes(n):
            nonlocal done
            done += n
            say(f"Checking {path.name} ({done / total * 100:.0f}%)")

        try:
            digest = sha256_of(path, on_bytes, stop)
        except OSError:
            continue
        if stop():
            return []
        for it in by_size[size]:
            if it["sha256"] == digest and it["id"] not in found:
                found[it["id"]] = _entry(it, path, label)
    return list(found.values())


def _entry(it: dict, path: Path, label: str, repo: bool = False) -> dict:
    size = it.get("size_bytes") or (repo_size(path) if repo else 0)
    return {"id": it["id"], "name": it["name"], "category": it["category"], "filename": it["filename"],
            "size_bytes": size, "path": str(path), "source": label, "repo": repo}


def _repo_snapshot(repo: Path) -> Path | None:
    try:
        rev = (repo / "refs" / "main").read_text().strip()
    except OSError:
        return None
    snap = repo / "snapshots" / rev
    return snap if snap.is_dir() else None


def _repo_complete(repo: Path) -> bool:
    snap = _repo_snapshot(repo)
    if snap is None or not (snap / "config.json").exists():
        return False
    if any(repo.glob("blobs/*.incomplete")):
        return False
    weights = [p for p in snap.rglob("*") if p.suffix in (".safetensors", ".bin")]
    return bool(weights) and all(p.exists() for p in weights)


def repo_size(repo: Path) -> int:
    snap = _repo_snapshot(repo)
    return sum(p.stat().st_size for p in snap.rglob("*") if p.is_file()) if snap else 0


def copy_jobs(entry: dict, models_dir: Path) -> list[tuple[Path, Path]]:
    """(from, to) pairs that put a found model into Lumira's own folder."""
    src = Path(entry["path"])
    if not entry.get("repo"):
        return [(src, models_dir / entry["category"] / entry["filename"])]
    dest = models_dir / "captioners" / "hub" / src.name
    snap = _repo_snapshot(src)
    if snap is None:
        return []
    jobs = [(p, dest / "snapshots" / snap.name / p.relative_to(snap)) for p in snap.rglob("*") if p.is_file()]
    return jobs + [(src / "refs" / "main", dest / "refs" / "main")]
