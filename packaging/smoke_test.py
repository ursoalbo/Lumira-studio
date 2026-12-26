#!/usr/bin/env python3
"""
Opens the finished download the way a person would and checks that it works:
from a folder with spaces, an apostrophe and Greek letters, with a home folder that must stay untouched.
Installs the real engine, starts ComfyUI, takes screenshots, moves the folder and starts again.

  --no-engine   skip the large download
"""
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "app"))
import platform_support as plat  # noqa: E402

KEY = plat.platform_key()
WORK = REPO / "build" / "smoke"
SHOTS = REPO / "build" / "screenshots"


def call(url, body=None):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.loads(resp.read())


def launchers(folder: Path):
    """The files to test, copied to the pretend USB stick."""
    for f in sorted((REPO / "dist").glob(f"Lumira-*-{KEY}*")):
        if f.suffix == ".zsync":
            continue
        if f.suffix == ".zip":
            subprocess.run(["ditto", "-x", "-k", f, folder], check=True)
            yield folder / "Lumira.app" / "Contents" / "MacOS" / "Lumira"
        else:
            shutil.copy2(f, folder / f.name)
            yield folder / f.name


def start(exe: Path, home: Path):
    env = {k: v for k, v in os.environ.items() if k.upper() in ("PATH", "SYSTEMROOT", "SYSTEMDRIVE", "WINDIR", "COMSPEC", "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE")}
    env.update(HOME=str(home), USERPROFILE=str(home), APPDATA=str(home / "AppData/Roaming"), LOCALAPPDATA=str(home / "AppData/Local"),
               APPIMAGE_EXTRACT_AND_RUN="1", LUMIRA_COMFY_ARGS="--cpu")
    log = exe_root(exe) / "logs" / "lumira.log"
    log.unlink(missing_ok=True)  # an old one would still say "running"
    proc = subprocess.Popen([str(exe), "--no-open"], env=env)
    for _ in range(240):
        time.sleep(0.5)
        if proc.poll() is not None:
            raise SystemExit(f"{exe.name} stopped with {proc.returncode}: {log.read_text(encoding='utf-8', errors='replace') if log.exists() else ''}")
        text = log.read_text(encoding="utf-8", errors="replace") if log.exists() else ""
        if "running at " in text:
            return proc, text.split("running at ")[1].split()[0]
    raise SystemExit("Lumira did not start within two minutes")


def exe_root(exe: Path) -> Path:
    bundle = next((p for p in exe.parents if p.suffix == ".app"), exe)
    return bundle.parent / "Lumira"


def quit_app(proc, url):
    call(url + "/api/shutdown", {})
    assert proc.wait(timeout=30) == 0, "Lumira did not quit cleanly"


def screenshot(url: str, name: str):
    exe = next((e for e in plat._browser_candidates() if os.path.exists(e)), None)
    if not exe:
        return print("no browser here for a screenshot")
    SHOTS.mkdir(parents=True, exist_ok=True)
    out = SHOTS / f"{KEY}-{name}.png"
    try:
        subprocess.run([exe, "--headless=new", "--no-sandbox", "--hide-scrollbars", "--window-size=1440,900", f"--user-data-dir={WORK / 'browser'}",
                        "--virtual-time-budget=6000", f"--screenshot={out}", url], timeout=60, capture_output=True)
    except subprocess.TimeoutExpired:
        pass
    print("screenshot:", out.name, out.exists())


def wait_for(url, what, minutes):
    last, end = "", time.monotonic() + minutes * 60
    while time.monotonic() < end:
        state = call(url + "/api/status")
        text = state["dl"]["text"]
        if text != last:
            last = text
            print("  ", text, flush=True)
        if state["dl"]["error"]:
            raise SystemExit(state["dl"]["error"])
        if what(state):
            return
        time.sleep(5)
    raise SystemExit("took too long")


def main():
    shutil.rmtree(WORK, ignore_errors=True)
    stick, home = WORK / "Στικάκι Lef's", WORK / "home"
    stick.mkdir(parents=True)
    home.mkdir()
    for exe in launchers(stick):
        began = time.monotonic()
        proc, url = start(exe, home)
        print(f"{exe.name}: up after {time.monotonic() - began:.1f} s")
        info = call(url + "/api/diagnostics")
        assert info["system"] == KEY and Path(info["root"]) == exe_root(exe).resolve(), info
        screenshot(url, "setup")
        quit_app(proc, url)

    if "--no-engine" not in sys.argv:
        proc, url = start(exe, home)
        began = time.monotonic()
        call(url + "/api/setup/run", {"ids": []})
        wait_for(url, lambda s: s["engine_ready"] and not s["dl"]["active"], 25)
        print(f"engine installed in {time.monotonic() - began:.0f} s")
        quit_app(proc, url)

        # The same stick in another computer: a new path, everything else the same.
        moved = WORK / "άλλο PC's"
        stick.rename(moved)
        exe = moved / exe.relative_to(stick)
        root = exe_root(exe)
        own = {**plat.portable_env(root), "HOME": str(home), "USERPROFILE": str(home)}
        python = plat.engine_python(root)
        code = ("import torch, torchvision, transformers, safetensors, av; "
                "print('torch', torch.__version__, 'cuda build', torch.version.cuda, 'mps', torch.backends.mps.is_available())")
        subprocess.run([python, "-s", "-c", code], check=True, env=own)
        proc, url = start(exe, home)
        assert call(url + "/api/status")["engine_ready"], "the engine was lost by moving the folder"
        # No graphics card here, so ComfyUI runs on the processor. It is started by Lumira, as usual.
        res = call(url + "/api/backend/start", {})
        assert res["ok"], res
        for _ in range(120):
            if call(url + "/api/status")["comfy_online"]:
                break
            time.sleep(2)
        else:
            raise SystemExit("ComfyUI did not start: " + (root / "logs/backend.log").read_text(encoding="utf-8", errors="replace")[-3000:])
        print("ComfyUI is online")
        screenshot(url, "main")
        quit_app(proc, url)

    left = [str(p.relative_to(home)) for p in home.rglob("*") if p.is_file()]
    assert not left, f"files left in the home folder: {left[:10]}"
    print("OK: nothing left in the home folder")


if __name__ == "__main__":
    main()
