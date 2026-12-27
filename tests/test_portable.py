"""
Run with: python -m unittest discover tests
Standard library only. Every folder has a space, an apostrophe and Greek letters in its name.
"""
import atexit
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from unittest import mock
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "app"))

import engine_setup  # noqa: E402
import model_scan  # noqa: E402
import platform_support as plat  # noqa: E402

# web_server makes Lumira's folders as soon as it is imported. They must not land in this repo.
_IMPORT_ROOT = tempfile.mkdtemp()
atexit.register(shutil.rmtree, _IMPORT_ROOT, ignore_errors=True)
with mock.patch.dict(os.environ, {"LUMIRA_ROOT": _IMPORT_ROOT}):
    import web_server  # noqa: E402


class TempCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="Δοκιμή Lef's ")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def put(self, rel: str, data: bytes) -> Path:
        path = self.tmp / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return path


class ScanTests(TempCase):
    MODEL = b"the real model" * 1000

    def setUp(self):
        super().setUp()
        self.catalog = {"unet": [{"id": "m1", "name": "Model 1", "category": "unet", "filename": "model1.safetensors",
                                  "size_bytes": len(self.MODEL), "sha256": hashlib.sha256(self.MODEL).hexdigest()}],
                        "captioners": [{"id": "c1", "name": "Cap", "category": "captioners", "filename": "org/cap"}]}
        (self.tmp / "home").mkdir()

    def scan(self, extra=(), drives=()):
        return model_scan.scan(self.catalog, self.tmp / "Lumira", list(extra), home=self.tmp / "home", drives=list(drives))

    def test_finds_a_renamed_copy_in_comfyui(self):
        path = self.put("home/ComfyUI/models/unet/renamed by me.safetensors", self.MODEL)
        found = self.scan()
        self.assertEqual([(f["id"], Path(f["path"])) for f in found], [("m1", path)])

    def test_same_name_and_size_but_other_content_is_not_a_match(self):
        self.put("home/ComfyUI/models/unet/model1.safetensors", b"x" * len(self.MODEL))
        self.assertEqual(self.scan(), [])

    def test_lumiras_own_folder_is_left_out(self):
        self.put("Lumira/models/unet/model1.safetensors", self.MODEL)
        self.assertEqual(self.scan(extra=[str(self.tmp)]), [])

    def test_finds_an_app_folder_on_another_drive(self):
        self.put("drive/AI stuff/ComfyUI_windows_portable/ComfyUI/models/unet/a.safetensors", self.MODEL)
        self.assertEqual(len(self.scan(drives=[self.tmp / "drive"])), 1)

    def test_follows_extra_model_paths(self):
        self.put("elsewhere/unet/a.safetensors", self.MODEL)
        self.put("home/ComfyUI/extra_model_paths.yaml", f"comfyui:\n  base_path: {self.tmp / 'elsewhere'}\n".encode())
        (self.tmp / "home/ComfyUI/models").mkdir()
        self.assertEqual(len(self.scan()), 1)

    def test_mac_shadow_files_are_ignored(self):
        self.put("home/ComfyUI/models/unet/._model1.safetensors", self.MODEL)
        self.assertEqual(self.scan(), [])

    def test_hugging_face_repo_only_when_complete(self):
        repo = "home/.cache/huggingface/hub/models--org--cap"
        self.put(f"{repo}/refs/main", b"abc")
        self.put(f"{repo}/snapshots/abc/config.json", b"{}")
        self.assertEqual(self.scan(), [])
        self.put(f"{repo}/snapshots/abc/model.safetensors", b"weights")
        found = self.scan()
        self.assertEqual([f["id"] for f in found], ["c1"])
        jobs = model_scan.copy_jobs(found[0], self.tmp / "models")
        self.assertEqual(len(jobs), 3)
        self.assertTrue(all(src.is_file() for src, _ in jobs))


class CaptionDownloadTests(TempCase):
    """The folder layout is the one huggingface_hub makes when symlinks are off."""

    def setUp(self):
        super().setUp()
        patch = mock.patch.object(web_server, "CAPTION_CACHE", self.tmp)
        patch.start()
        self.addCleanup(patch.stop)
        self.repo = web_server.hf_repo_dir("org/cap")

    def test_progress_counts_finished_and_unfinished_files(self):
        self.assertEqual(web_server.downloaded_bytes(self.repo), 0)
        done = self.put("hub/models--org--cap/snapshots/abc/config.json", b"12345")
        part = self.put("hub/models--org--cap/blobs/aa.bb.incomplete", b"123")
        self.assertEqual(web_server.downloaded_bytes(self.repo), 8)
        web_server.drop_unfinished(self.repo)
        self.assertFalse(part.exists())
        self.assertTrue(done.exists())
        self.assertEqual(web_server.downloaded_bytes(self.repo), 5)

    def test_a_model_in_parts_is_installed_only_with_all_of_them(self):
        snap = "hub/models--org--cap/snapshots/abc"
        self.put("hub/models--org--cap/refs/main", b"abc")
        self.put("hub/models--org--cap/snapshots/old/model.safetensors.index.json", b'{"weight_map": {"a": "gone.safetensors"}}')
        index = {"weight_map": {"a": "m-1.safetensors", "b": "m-2.safetensors"}}
        self.put(f"{snap}/model.safetensors.index.json", json.dumps(index).encode())
        big = b"x" * (11 * 1024 * 1024)
        self.put(f"{snap}/m-1.safetensors", big)
        installed = web_server.StudioState.is_hf_repo_installed
        self.assertFalse(installed(None, "org/cap"))
        self.put(f"{snap}/m-2.safetensors", big)
        self.assertTrue(installed(None, "org/cap"))
        self.put(f"{snap}/model.safetensors.index.json", b"[]")
        self.assertFalse(installed(None, "org/cap"))


class UpdateTests(TempCase):
    def test_add_ons_survive_a_comfyui_update(self):
        self.put("old/custom_nodes/my_node/node.py", b"mine")
        self.put("old/custom_nodes/single.py", b"mine")
        self.put("old/custom_nodes/shipped.py", b"old version")
        self.put("old/models/loras/mine.safetensors", b"mine")
        self.put("new/custom_nodes/shipped.py", b"new version")
        self.put("new/models/loras/put_loras_here", b"")
        read_only = self.put("old/custom_nodes/shipped_dir/.git/object", b"x")
        self.put("new/custom_nodes/shipped_dir/a.py", b"")
        read_only.chmod(0o444)
        engine_setup._keep_additions(self.tmp / "old", self.tmp / "new")
        engine_setup._remove(self.tmp / "old")
        nodes = self.tmp / "new/custom_nodes"
        self.assertEqual((nodes / "my_node/node.py").read_bytes(), b"mine")
        self.assertEqual((nodes / "single.py").read_bytes(), b"mine")
        self.assertEqual((nodes / "shipped.py").read_bytes(), b"new version")
        self.assertEqual((self.tmp / "new/models/loras/mine.safetensors").read_bytes(), b"mine")
        self.assertFalse((self.tmp / "old").exists())


class PlatformTests(TempCase):
    def test_an_engine_from_the_old_installer_is_used_until_the_new_one_is_there(self):
        old = self.put("engine/ComfyUI/.venv/Scripts/python.exe", b"")
        new = self.put("engine/windows-x64/python/python.exe", b"")
        with mock.patch.object(plat, "IS_WINDOWS", True):
            self.assertEqual(plat.engine_python(self.tmp), old)
            self.put("engine/windows-x64/engine.json", b"{}")
            self.assertEqual(plat.engine_python(self.tmp), new)

    def test_every_cache_stays_in_the_folder(self):
        env = plat.portable_env(self.tmp)
        for name in ("HF_HOME", "HF_HUB_CACHE", "TORCH_HOME", "XDG_CACHE_HOME", "PIP_CACHE_DIR", "TMPDIR", "TEMP", "TMP"):
            self.assertTrue(env[name].startswith(str(self.tmp)), name)

    def test_mirror_copies_changes_and_never_into_itself(self):
        self.put("src/a.txt", b"one")
        self.put("src/sub/b.txt", b"two")
        self.assertTrue(plat.mirror_folder(self.tmp / "src", self.tmp / "dest"))
        self.assertEqual((self.tmp / "dest/sub/b.txt").read_bytes(), b"two")
        with self.assertRaises(RuntimeError):
            plat.mirror_folder(self.tmp / "src", self.tmp / "src" / "copy")

    def test_this_computer_can_be_described(self):
        used, total = plat.ram_bytes()
        self.assertTrue(0 < used < total)
        self.assertEqual(plat.machine_id(), plat.machine_id())
        self.assertTrue(plat.filesystem_type(self.tmp))

    def test_stopping_a_process_stops_its_children(self):
        code = ("import subprocess,sys,time; p=subprocess.Popen([sys.executable,'-c','import time;time.sleep(60)']);"
                "print(p.pid,flush=True); time.sleep(60)")
        proc = plat.popen_group([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
        child = int(proc.stdout.readline())
        plat.stop_process(proc)
        proc.stdout.close()
        time.sleep(0.5)
        self.assertFalse(_alive(child))


def _alive(pid: int) -> bool:
    if plat.IS_WINDOWS:
        return str(pid) in subprocess.run(["tasklist", "/FI", f"PID eq {pid}"], capture_output=True, text=True).stdout
    out = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True).stdout.strip()
    return bool(out) and not out.startswith("Z")


class RunnerTests(TempCase):
    """comfy_runner.py starts ComfyUI. It keeps watching its stdin the whole time."""

    def run_script(self, code: str):
        self.put("comfy/main.py", code.encode())
        proc = subprocess.Popen([sys.executable, str(REPO / "app/comfy_runner.py"), str(self.tmp / "comfy"), "main.py", "x"],
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        self.addCleanup(proc.stdout.close)
        self.addCleanup(proc.wait)
        self.addCleanup(proc.kill)
        return proc

    def test_watching_stdin_does_not_block_the_program(self):
        proc = self.run_script("import time; time.sleep(1)\nimport os, sys, ssl, sqlite3, ctypes, subprocess\n"
                               "os.fstat(0); sys.stdin.isatty(); subprocess.run([sys.executable, '-c', 'pass'], check=True)\n"
                               "print('fine', sys.argv[1], flush=True)")
        self.assertEqual(proc.wait(timeout=30), 0)
        self.assertEqual(proc.stdout.read().strip(), "fine x")

    def test_it_ends_when_lumira_goes_away(self):
        proc = self.run_script("import time; print('up', flush=True); time.sleep(60)")
        self.assertEqual(proc.stdout.readline().strip(), "up")
        proc.stdin.close()
        self.assertEqual(proc.wait(timeout=10), 0)


class LockTests(unittest.TestCase):
    def test_every_package_is_pinned_by_hash(self):
        for key in engine_setup.SYSTEMS:
            text = (engine_setup.LOCK_DIR / f"{key}.lock").read_text(encoding="utf-8")
            packages = [ln for ln in text.splitlines() if "==" in ln and not ln.startswith(("#", " "))]
            self.assertGreater(len(packages), 50, key)
            self.assertTrue(all(ln.endswith("\\") for ln in packages), key)
            # PyTorch uses Triton if it is there, and Triton needs a C compiler on the computer.
            # Vendor triton wheels (triton-rocm, pytorch-triton-xpu) ship with torch and are fine.
            self.assertNotRegex(text, r"(?m)^triton==")
            # Every non-macOS engine uses a vendor torch build (CUDA, ROCm or XPU); macOS uses plain PyPI torch.
            torch = next(ln for ln in packages if ln.startswith("torch=="))
            self.assertEqual("+" in torch, key != "macos-arm64", key)

    def test_catalog_downloads_have_checksums(self):
        catalog = json.loads((REPO / "app/models_catalog.json").read_text(encoding="utf-8"))
        for it in (i for group in catalog.values() for i in group if i["category"] != "captioners"):
            self.assertRegex(it.get("sha256", ""), r"^[0-9a-f]{64}$", it["id"])


class ServerTests(TempCase):
    """Starts the real app with an empty Lumira folder."""

    def setUp(self):
        super().setUp()
        self.root = self.tmp / "Lumira"
        self.root.mkdir()
        self.secret = self.put("secret.txt", b"do not touch")
        self.host_model = self.put("ComfyUI/models/unet/mine.safetensors", b"the user's own file")
        plat.save_machine_settings(self.root, {"in_place": {"unet/model1.safetensors": str(self.host_model)}})
        env = {**os.environ, "LUMIRA_ROOT": str(self.root)}
        self.proc = subprocess.Popen([sys.executable, str(REPO / "app/web_server.py"), "--launched", "--no-open"], env=env,
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        self.addCleanup(self._stop)
        self.url = self.proc.stdout.readline().split(" at ")[1].strip()

    def _stop(self):
        self.proc.kill()
        self.proc.wait()
        self.proc.stdout.close()

    def call(self, path, body=None, headers=None):
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(self.url + path, data=data, headers={"Content-Type": "application/json", **(headers or {})})
        try:
            with urllib.request.urlopen(req, timeout=20) as resp:
                return resp.status, resp.read()
        except urllib.error.HTTPError as err:
            with err:
                return err.code, err.read()

    def test_app(self):
        self.assertEqual(self.call("/")[0], 200)
        for path in ("/api/status", "/api/diagnostics", "/api/setup/plan", "/api/models", "/api/scan", "/api/config"):
            with self.subTest(path):
                self.assertEqual(self.call(path)[0], 200)
        info = json.loads(self.call("/api/diagnostics")[1])
        self.assertEqual(info["system"], plat.platform_key())

        # Other websites open in the same browser must not reach Lumira.
        self.assertEqual(self.call("/api/models/delete", {}, {"Origin": "https://evil.example"})[0], 403)
        self.assertEqual(self.call("/api/status", headers={"Host": "evil.example"})[0], 403)

        # No request may touch files outside the Lumira folder.
        for name in ("../../secret.txt", "..\\..\\secret.txt", str(self.secret)):
            with self.subTest(name):
                self.call("/api/delete_image", {"name": name})
                self.assertEqual(json.loads(self.call("/api/gallery/batch_delete", {"names": [name]})[1])["removed"], 0)
                self.call("/api/models/delete", {"category": "unet", "filename": name})
                self.call("/api/models/delete", {"category": "../..", "filename": "secret.txt"})
                self.call("/api/library/delete", {"category": "..", "id": name})
                self.assertEqual(self.secret.read_bytes(), b"do not touch")
        self.assertEqual(self.call("/api/models/download", {"items": [
            {"category": "unet", "filename": "../../x.safetensors", "url": "https://example.com/x"}]})[0], 400)

        # Deleting several images skips names that are not plain and still deletes the rest.
        for name in ("a..b.png", "keep.png"):
            (self.root / "output" / name).write_bytes(b"image")
        status, reply = self.call("/api/gallery/batch_delete", {"names": ["", None, "C:keep.png", "gone.png", "a..b.png"]})
        self.assertEqual((status, json.loads(reply)["removed"]), (200, 1))
        self.assertEqual([p.name for p in (self.root / "output").iterdir()], ["keep.png"])

        # A model used from this computer is only forgotten, never deleted.
        self.call("/api/models/delete", {"category": "unet", "filename": "model1.safetensors"})
        self.assertTrue(self.host_model.exists())
        self.assertEqual(plat.load_machine_settings(self.root)["in_place"], {})

        # The app quits when its launcher goes away.
        self.proc.stdin.close()
        self.assertEqual(self.proc.wait(timeout=20), 0)
        self.assertEqual(sorted(p.name for p in self.tmp.iterdir()), ["ComfyUI", "Lumira", "secret.txt"])


if __name__ == "__main__":
    unittest.main()
