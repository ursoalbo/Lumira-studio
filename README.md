<p align="center">
  <img src="docs/icon.png" width="96" alt="Lumira Studio Icon" />
</p>

<h1 align="center">Lumira Studio</h1>

<p align="center">
  <strong>Your own private, portable AI image studio — running 100% on your PC.</strong><br/>
  No subscriptions. No accounts. No cloud uploads. No confusing node graphs.
</p>

<p align="center">
  <img alt="Platform" src="https://img.shields.io/badge/platform-Windows%2010%20%2F%2011-6366f1?style=flat-square" />
  <img alt="GPU" src="https://img.shields.io/badge/GPU-NVIDIA%20CUDA-34d399?style=flat-square" />
  <img alt="Portable" src="https://img.shields.io/badge/portable-USB%20%2F%20External%20Drive-8b5cf6?style=flat-square" />
  <img alt="License" src="https://img.shields.io/badge/license-MIT-94a3b8?style=flat-square" />
</p>

<p align="center">
  <img src="docs/ui_preview.jpg" alt="Lumira Studio UI Preview" width="100%" />
</p>

---

## Why Lumira?

Most local AI image tools require hours of setup, command-line tricks, and messy folders scattered across your hard drive.

**Lumira Studio** wraps the latest open-source image AI (**Qwen-Image 2.1 Uncensored Omni v0.2**) and offline image-to-prompt AI (**JoyCaption Beta One**) into one **clean, friendly desktop app** that lives inside a **single portable folder**.

- Copy it to an **external SSD or USB drive**.
- Take it to **another PC**.
- Double-click **`Start.bat`** and start creating!

<p align="center">
  <img src="docs/features_overview.jpg" alt="Everything Inside Lumira Studio" width="100%" />
</p>

---

## How It Works (3 Easy Steps)

<p align="center">
  <img src="docs/how_it_works.jpg" alt="How Lumira Works in 3 Easy Steps" width="100%" />
</p>

### 1. Download & Run `Install.bat` *(one time only)*
1. Click the green **Code → Download ZIP** button at the top of this page (or `git clone https://github.com/ursoalbo/Lumira-studio.git`).
2. Extract it anywhere you like (for example `D:\Lumira`).
3. Double-click **`Install.bat`**.  
   It automatically sets up a self-contained **Python + ComfyUI + PyTorch CUDA** engine strictly inside `Lumira\engine\` — nothing is installed into your Windows system folder.

### 2. Click `⚡ Setup`
When Lumira opens, click the glowing **`⚡ Setup`** button in the top bar.
- Lumira automatically checks your **GPU**, **VRAM**, **RAM**, and **free disk space**.
- Pick **★ Recommended for This PC** (or **⚙ Custom Install** to choose your own models).
- Anything already downloaded is **skipped automatically**.

### 3. Create!
Type what you imagine, pick a ratio (**`1:1`**, **`3:4`**, **`4:3`**, **`9:16`**, **`16:9`**) and resolution (**`512`** up to **`2048 · 2K`**), and hit **`Generate`**.

---

## What You Can Do Inside Lumira

| Feature | What it does for you |
| :--- | :--- |
| **✨ Draft 4× → High-Res** | Renders 4 fast previews in your chosen aspect ratio, lets you pick the winner, then renders it full-res with **Same Seed** or **I2I Lock**! |
| **👤 Asset Library** | Save **Characters**, **Clothing**, **Items**, and **Environments** — mix up to 4 references together in the same scene for consistent identity. |
| **🎞 5× Character Sheet** | One click creates 5 consistent angles (front, 3/4 left/right, side profile, full body) from a single character photo. |
| **🔍 Offline Image → Prompt** | Drag & drop any image and click **Extract** — built-in **JoyCaption Beta One (4-bit, Uncensored)** writes a detailed prompt for you (or switch to lighter **Florence-2-large**). |
| **✨ Offline Prompt Enhancer** | Turns a short idea like *"knight in the rain"* into a rich, photorealistic prompt instantly — no internet or external API needed. |
| **⇄ Before / After Wipe Slider** | Drag a divider right over the preview to compare your reference image and generated result. |
| **🖌 Mask Brush & ↑ Upscale 2×** | Paint a mask over any area to edit, or upscale any image **2×** with **RealESRGAN**. |
| **📂 Drag & Drop Prompt Recall** | Drop a Lumira PNG back onto the window to instantly restore its exact prompt, seed, steps, and CFG. |
| **💾 Truly Portable** | All models, caches, settings, and your Asset Library live inside one folder. Hit **Mirror to USB** or **Export Backup .zip** in Settings anytime. |

---

## System Requirements

| Component | Minimum | Recommended |
| :--- | :--- | :--- |
| **OS** | Windows 10 (64-bit) | Windows 10 / 11 (64-bit) |
| **GPU** | NVIDIA GPU with 8 GB VRAM | NVIDIA RTX 3060 12 GB or better |
| **RAM** | 16 GB | 32–64 GB |
| **Disk Space** | ~20 GB free | ~35 GB free (SSD recommended) |
| **Other** | [Git for Windows](https://git-scm.com/download/win) *(for `Install.bat`)* | Up-to-date NVIDIA Game Ready / Studio driver |

> **Tip:** Lumira uses your PC's own GPU memory efficiently (DynamicVRAM), so a **12 GB RTX 3060** runs the full **BF16** model cleanly (~30 seconds per `1024×1024` image in **Fast 8s** mode).

---

## Folder Structure

Everything stays neatly inside **one folder**:

```text
Lumira/
├── Install.bat             # One-time engine bootstrapper (for fresh downloads)
├── Start.bat               # Double-click launcher (auto-updates paths on any drive)
├── app/                    # Lightweight web UI, local server & Model Manager
├── engine/                 # Bundled Python 3.13 + ComfyUI + PyTorch CUDA
├── models/                 # Diffusion models, encoders, VAE, LoRAs, JoyCaption, upscaler
├── library/                # Your saved Characters, Clothing, Items & Environments
├── cache/                  # Isolated caches (zero-trace on other PCs)
├── output/                 # Your generated images
├── backups/                # Optional .zip snapshots of your Library & settings
└── logs/                   # backend.log for easy troubleshooting
```

---

## Frequently Asked Questions

**Does Lumira send my images or prompts anywhere?**  
No. After the one-time download, everything runs **100% offline** on your own computer.

**Can I move it to an external hard drive?**  
Yes! Copy the whole `Lumira` folder to any drive letter (`E:\`, `F:\`, etc.) and double-click `Start.bat`. Lumira automatically adjusts its internal paths on launch.

**How do I close it cleanly?**  
Click **`⏻ Quit`** in the top-right bar — it stops ComfyUI, cleans up temporary reference files, and frees all GPU memory.

**Can I verify my installation?**  
```powershell
engine\python\python.exe app\qa_check.py
```

---

## Credits & Powered By

Lumira Studio is built on top of amazing open-source work:
- [Qwen / Qwen-Image 2.1](https://huggingface.co/Qwen/Qwen-Image-2.1)
- [ChatR Labs — Qwen-Image-2.1 Uncensored Omni](https://huggingface.co/chatrlabs/Qwen-Image-2.1-Uncensored-Omni-Quantized)
- [ComfyUI](https://github.com/comfyanonymous/ComfyUI)
- [JoyCaption Beta One](https://huggingface.co/fancyfeast/llama-joycaption-beta-one-hf-llava) & [4-bit quant](https://huggingface.co/heavlav/llama-joycaption-beta-one-hf-llava-4bit)
- [Microsoft Florence-2](https://huggingface.co/microsoft/Florence-2-large)
- [Real-ESRGAN](https://github.com/xinntao/Real-ESRGAN)

---

## Contributors

- **Somnius** — inspiration, local LLM/AI workflow benchmarks, and contributions

---

## License

Lumira Studio's own code is licensed under the **[MIT License](LICENSE)**.  
Downloaded models and third-party components are governed by their respective licenses.
