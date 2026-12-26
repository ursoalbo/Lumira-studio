#!/usr/bin/env python3
"""
Builds the downloads for one system into dist/. Run it on that system.

  Linux:   Lumira-<version>-linux-x64.AppImage (with its .zsync for updates) and .run
  Windows: Lumira-<version>-windows-x64.exe
  macOS:   Lumira-<version>-macos-arm64.zip (holds Lumira.app)

Needs Python 3.10+ and Rust. Everything downloaded is checked against a fixed SHA-256.
"""
import gzip
import hashlib
import io
import os
import plistlib
import shutil
import struct
import subprocess
import sys
import tarfile
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "app"))
sys.dont_write_bytecode = True
import engine_setup  # noqa: E402
import platform_support as plat  # noqa: E402

LAUNCHER, DIST, WORK = REPO / "launcher", REPO / "dist", REPO / "build"
PAYLOAD = LAUNCHER / "payload"
APP_ID = "io.github.ursoalbo.lumira-studio"
UPDATE_INFO = "gh-releases-zsync|ursoalbo|Lumira-studio|latest|Lumira-*-linux-x64.AppImage.zsync"
TARGETS = {"windows-x64": "x86_64-pc-windows-msvc", "linux-x64": "x86_64-unknown-linux-musl", "macos-arm64": "aarch64-apple-darwin"}
APPIMAGETOOL = ("https://github.com/AppImage/appimagetool/releases/download/1.9.1/appimagetool-x86_64.AppImage",
                "ed4ce84f0d9caff66f50bcca6ff6f35aae54ce8135408b3fa33abfc3cb384eb0")
RUNTIME = ("https://github.com/AppImage/type2-runtime/releases/download/20251108/runtime-x86_64",
           "2fca8b443c92510f1483a883f60061ad09b46b978b2631c807cd873a47ec260d")


def fetch(url: str, sha: str) -> Path:
    path = WORK / "downloads" / f"{sha[:12]}-{url.rsplit('/', 1)[1]}"
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists() or hashlib.sha256(path.read_bytes()).hexdigest() != sha:
        with urllib.request.urlopen(url, timeout=60) as resp:
            data = resp.read()
        if hashlib.sha256(data).hexdigest() != sha:
            raise SystemExit(f"{url} does not match its checksum")
        path.write_bytes(data)
    return path


def write_tar(dest: Path, members):
    """members: (name, bytes, executable). Fixed times and owners, so builds repeat exactly."""
    with dest.open("wb") as raw, gzip.GzipFile(filename="", fileobj=raw, mode="wb", mtime=0) as gz, \
            tarfile.open(fileobj=gz, mode="w", format=tarfile.PAX_FORMAT) as tar:
        for name, data, executable in members:
            info = tarfile.TarInfo(name)
            info.size, info.mode = len(data), 0o755 if executable else 0o644
            tar.addfile(info, io.BytesIO(data))


def app_files():
    tracked = subprocess.check_output(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard", "app"], cwd=REPO).decode().split("\0")
    for name in sorted(filter(None, tracked)):
        rel = name.removeprefix("app/")
        # VERSION is written by the launcher, after everything else.
        if rel != "VERSION" and (REPO / name).is_file():
            yield rel, (REPO / name).read_bytes(), False


def python_files(archive: Path):
    with tarfile.open(archive, "r:gz") as tar:
        for m in tar:
            rel = m.name.split("/", 1)[-1]
            if m.isfile() and engine_setup.wanted_python_file(rel):
                yield rel, tar.extractfile(m).read(), bool(m.mode & 0o111)


def make_payload(key: str) -> str:
    PAYLOAD.mkdir(parents=True, exist_ok=True)
    version = (REPO / "app" / "VERSION").read_text().strip()
    url, sha = engine_setup.SYSTEMS[key]["python"]
    files = list(app_files())
    missing = {"web_server.py", "cacert.pem", "models_catalog.json", *(f"locks/{k}.lock" for k in TARGETS)} - {f[0] for f in files}
    if missing:
        raise SystemExit(f"Not in the package (ignored by Git?): {sorted(missing)}")
    write_tar(PAYLOAD / "app.tar.gz", files)
    write_tar(PAYLOAD / "python.tar.gz", python_files(fetch(url, sha)))
    (PAYLOAD / "app.version").write_text(version)
    (PAYLOAD / "python.sha256").write_text(sha)
    shutil.copy2(REPO / "app" / "lumira.ico", PAYLOAD / "lumira.ico")
    return version


def write_icns(png: Path, icns: Path):
    data = png.read_bytes()
    entry = b"ic08" + struct.pack(">I", len(data) + 8) + data
    icns.write_bytes(b"icns" + struct.pack(">I", len(entry) + 8) + entry)


def package_linux(exe: Path, name: str, version: str):
    data = exe.read_bytes()
    head = (REPO / "packaging" / "lumira.run.sh").read_text()
    head = head.replace("@SIZE@", str(len(data))).replace("@SHA256@", hashlib.sha256(data).hexdigest())
    run = DIST / f"{name}.run"
    run.write_bytes(head.encode() + data)
    run.chmod(0o755)

    # App managers such as Gear Lever read the name, version, description and icon from these files,
    # and look for updates with UPDATE_INFO. That needs the .zsync file in the release as well.
    packaging, appdir = REPO / "packaging", WORK / "Lumira.AppDir"
    shutil.rmtree(appdir, ignore_errors=True)
    icons, metainfo = appdir / "usr/share/icons/hicolor/256x256/apps", appdir / "usr/share/metainfo"
    icons.mkdir(parents=True)
    metainfo.mkdir(parents=True)
    shutil.copy2(exe, appdir / "AppRun")
    for folder in (appdir, icons):
        shutil.copy2(packaging / "lumira.png", folder / "lumira.png")
    date = subprocess.check_output(["git", "log", "-1", "--format=%cs"], cwd=REPO, text=True).strip()
    for source, dest in (("lumira.desktop", appdir / f"{APP_ID}.desktop"), ("lumira.metainfo.xml", metainfo / f"{APP_ID}.metainfo.xml")):
        dest.write_text((packaging / source).read_text(encoding="utf-8").replace("@VERSION@", version).replace("@DATE@", date), encoding="utf-8")
    tool = fetch(*APPIMAGETOOL)
    tool.chmod(0o755)
    env = {**os.environ, "ARCH": "x86_64", "APPIMAGE_EXTRACT_AND_RUN": "1"}
    image = DIST / f"{name}.AppImage"
    # The .zsync file goes into the current folder.
    subprocess.run([tool, "--no-appstream", "--updateinformation", UPDATE_INFO, "--runtime-file", fetch(*RUNTIME), appdir, image], check=True, env=env, cwd=DIST)
    header = Path(f"{image}.zsync").read_bytes().split(b"\n\n", 1)[0].decode()
    if f"SHA-1: {hashlib.sha1(image.read_bytes()).hexdigest()}" not in header or f"URL: {image.name}" not in header:
        raise SystemExit("The .zsync file does not belong to this AppImage")


def package_macos(exe: Path, name: str, version: str):
    app = WORK / "Lumira.app"
    shutil.rmtree(app, ignore_errors=True)
    (app / "Contents" / "MacOS").mkdir(parents=True)
    (app / "Contents" / "Resources").mkdir()
    shutil.copy2(exe, app / "Contents" / "MacOS" / "Lumira")
    write_icns(REPO / "packaging" / "lumira.png", app / "Contents" / "Resources" / "lumira.icns")
    (app / "Contents" / "Info.plist").write_bytes(plistlib.dumps({
        "CFBundleName": "Lumira", "CFBundleDisplayName": "Lumira Studio", "CFBundleExecutable": "Lumira",
        "CFBundleIdentifier": APP_ID, "CFBundlePackageType": "APPL", "CFBundleIconFile": "lumira",
        "CFBundleShortVersionString": version, "CFBundleVersion": version, "LSMinimumSystemVersion": "14.0", "NSHighResolutionCapable": True, "LSUIElement": True}))
    # "-" signs without a certificate. Apple Silicon needs at least that.
    subprocess.run(["codesign", "--force", "--sign", "-", app], check=True)
    subprocess.run(["ditto", "-c", "-k", "--keepParent", app, DIST / f"{name}.zip"], check=True)


def main():
    key = plat.platform_key()
    target = TARGETS[key]
    version = make_payload(key)
    if "--payload-only" in sys.argv:
        return
    subprocess.run(["cargo", "build", "--release", "--locked", "--target", target], cwd=LAUNCHER, check=True)
    exe = LAUNCHER / "target" / target / "release" / ("Lumira.exe" if plat.IS_WINDOWS else "Lumira")
    DIST.mkdir(exist_ok=True)
    name = f"Lumira-{version}-{key}"
    if key == "linux-x64":
        package_linux(exe, name, version)
    elif key == "macos-arm64":
        package_macos(exe, name, version)
    else:
        shutil.copy2(exe, DIST / f"{name}.exe")
    for f in sorted(DIST.glob(f"{name}*")):
        print(f"{hashlib.sha256(f.read_bytes()).hexdigest()}  {f.name}  {f.stat().st_size / 1024**2:.1f} MB")


if __name__ == "__main__":
    main()
