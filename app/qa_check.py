"""
Automated QA Smoke-Test for Qwen-Image 2.1 Studio (Portable).
Run with:
  engine\\python\\python.exe app\\qa_check.py
  engine\\python\\python.exe app\\qa_check.py --live   (also boots ComfyUI & generates 512x512 test)
"""
import argparse
import json
import py_compile
import subprocess
import sys
import time
from pathlib import Path
from urllib.request import Request, urlopen

APP_DIR = Path(__file__).resolve().parent
ROOT_DIR = APP_DIR.parent
COMFY_DIR = ROOT_DIR / "engine" / "ComfyUI"
COMFY_PY = COMFY_DIR / ".venv" / "Scripts" / "python.exe"
MODELS_DIR = ROOT_DIR / "models"
OUTPUT_DIR = ROOT_DIR / "output"
EXTRA_PATHS = ROOT_DIR / "engine" / "extra_model_paths.yaml"


def ok(msg):
    print(f"[PASS] {msg}")


def fail(msg):
    print(f"[FAIL] {msg}")
    sys.exit(1)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true", help="Boot ComfyUI and run a 512x512 pixel integrity test")
    args = parser.parse_args()

    print(f"=== QA Check for {ROOT_DIR} ===")

    # 1. Compile all Python modules
    for mod in ("studio.pyw", "model_manager.py", "hardware.py", "ui_helpers.py", "caption_helper.py", "qa_check.py"):
        p = APP_DIR / mod
        if not p.exists():
            fail(f"Missing module: {p}")
        py_compile.compile(str(p), doraise=True)
    ok("All 6 Python modules compile cleanly")

    # 2. Check pyvenv.cfg portability
    cfg = COMFY_DIR / ".venv" / "pyvenv.cfg"
    if not cfg.exists():
        fail("Missing .venv/pyvenv.cfg")
    txt = cfg.read_text(encoding="utf-8", errors="replace")
    expected_home = str(ROOT_DIR / "engine" / "python")
    if expected_home.lower() in txt.lower():
        ok(f"pyvenv.cfg points to portable home: {expected_home}")
    else:
        print(f"[WARN] pyvenv.cfg home does not match {expected_home} (Start.bat fixes this automatically on launch)")

    # 3. Check torch + CUDA inside portable venv
    out = subprocess.check_output(
        [str(COMFY_PY), "-c", "import torch, PIL; print(torch.__version__, torch.cuda.is_available())"],
        text=True,
        timeout=60,
    ).strip()
    if "True" in out:
        ok(f"Portable venv CUDA ready: torch {out}")
    else:
        fail(f"CUDA unavailable in portable venv: {out}")

    # 4. Check models exist & are non-truncated
    checks = [
        ("diffusion_models/qwen-image-2.1-omni-v0.2-BF16.safetensors", 12.0),
        ("text_encoders/qwen3vl_8b_w4a8.safetensors", 5.0),
        ("vae/qwen_image_2.1_vae_bf16.safetensors", 0.5),
        ("loras/chatrlabs-omni-turbo-v0.2-8step-fp32.safetensors", 0.5),
    ]
    for rel, min_gb in checks:
        p = MODELS_DIR / rel
        if p.exists():
            gb = p.stat().st_size / (1024**3)
            if gb < min_gb:
                fail(f"Model appears truncated: {rel} ({gb:.2f} GB < {min_gb} GB)")
            ok(f"Model intact: {rel} ({gb:.2f} GB)")
        else:
            print(f"[WARN] Optional/recommended model not yet downloaded: {rel}")

    # 5. Optional live test
    if args.live:
        print("--- Starting live ComfyUI 512x512 test ---")
        proc = subprocess.Popen(
            [
                str(COMFY_PY),
                "main.py",
                "--listen",
                "127.0.0.1",
                "--port",
                "8199",
                "--extra-model-paths-config",
                str(EXTRA_PATHS),
                "--output-directory",
                str(OUTPUT_DIR),
            ],
            cwd=str(COMFY_DIR),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            up = False
            for _ in range(40):
                time.sleep(1.5)
                try:
                    with urlopen("http://127.0.0.1:8199/system_stats", timeout=2) as r:
                        if r.status == 200:
                            up = True
                            break
                except Exception:
                    pass
            if not up:
                fail("ComfyUI did not respond on port 8199")
            ok("ComfyUI booted cleanly on port 8199")

            wf = {
                "1": {"class_type": "CLIPLoader", "inputs": {"clip_name": "qwen3vl_8b_w4a8.safetensors", "type": "qwen_image", "device": "default"}},
                "2": {"class_type": "VAELoader", "inputs": {"vae_name": "qwen_image_2.1_vae_bf16.safetensors"}},
                "3": {"class_type": "UNETLoader", "inputs": {"unet_name": "qwen-image-2.1-omni-v0.2-BF16.safetensors", "weight_dtype": "default"}},
                "4": {"class_type": "LoraLoaderBypassModelOnly", "inputs": {"model": ["3", 0], "lora_name": "chatrlabs-omni-turbo-v0.2-8step-fp32.safetensors", "strength_model": 1.0}},
                "5": {"class_type": "QwenImage21Cache", "inputs": {"model": ["4", 0], "device": "auto", "dtype": "default"}},
                "6": {"class_type": "ModelSamplingFlux", "inputs": {"model": ["5", 0], "max_shift": 0.6935483870967742, "base_shift": 0.5, "width": 512, "height": 512}},
                "7": {"class_type": "TextEncodeQwenImage21", "inputs": {"clip": ["1", 0], "prompt": "a bright red apple on a wooden table", "negative_prompt": "", "resolution": 512}},
                "8": {"class_type": "EmptyLatentImage", "inputs": {"width": 512, "height": 512, "batch_size": 1}},
                "9": {"class_type": "KSampler", "inputs": {"model": ["6", 0], "positive": ["7", 0], "negative": ["7", 1], "latent_image": ["8", 0], "seed": 42, "steps": 4, "cfg": 1.0, "sampler_name": "er_sde", "scheduler": "simple", "denoise": 1.0}},
                "10": {"class_type": "VAEDecode", "inputs": {"samples": ["9", 0], "vae": ["2", 0]}},
                "12": {"class_type": "SaveImage", "inputs": {"images": ["10", 0], "filename_prefix": "qa_test"}},
            }
            req = Request("http://127.0.0.1:8199/prompt", data=json.dumps({"prompt": wf}).encode(), headers={"Content-Type": "application/json"}, method="POST")
            pid = json.loads(urlopen(req, timeout=20).read().decode())["prompt_id"]
            out_img = None
            for _ in range(90):
                time.sleep(1.5)
                hist = json.loads(urlopen(f"http://127.0.0.1:8199/history/{pid}", timeout=10).read().decode())
                if pid in hist:
                    out_img = hist[pid]["outputs"]["12"]["images"][0]["filename"]
                    break
            if not out_img:
                fail("Timed out waiting for QA test image")
            img_path = OUTPUT_DIR / out_img
            mean_check = subprocess.check_output(
                [str(COMFY_PY), "-c", f"import numpy as np; from PIL import Image; a=np.array(Image.open(r'{img_path}')); print(round(float(a.mean()),1))"],
                text=True,
            ).strip()
            mean_val = float(mean_check)
            img_path.unlink(missing_ok=True)
            if mean_val < 5 or mean_val > 250:
                fail(f"Generated image looks blank/NaN (mean={mean_val})")
            ok(f"Live 512x512 generation passed pixel check (mean={mean_val}) and temp file cleaned")
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except Exception:
                proc.kill()

    print("=== ALL QA CHECKS PASSED ===")


if __name__ == "__main__":
    main()
