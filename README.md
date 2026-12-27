<p align="center">
  <img src="docs/icon.png" width="96" alt="Lumira Studio Icon" />
</p>

<h1 align="center">Lumira Studio</h1>

<p align="center">
  <strong>Your own private, portable AI image studio — running 100% on your PC.</strong><br/>
  No subscriptions. No accounts. No cloud uploads. No confusing node graphs.
</p>

<p align="center">
  <img alt="Platform" src="https://img.shields.io/badge/platform-Windows%20%7C%20Linux%20%7C%20macOS-6366f1?style=flat-square" />
  <img alt="GPU" src="https://img.shields.io/badge/GPU-NVIDIA%20%7C%20AMD%20%7C%20Intel%20%7C%20Apple%20Silicon-34d399?style=flat-square" />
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
- Double-click **Lumira** and start creating. The same drive works on **Windows, Linux and macOS**.

<p align="center">
  <img src="docs/features_overview.jpg" alt="Everything Inside Lumira Studio" width="100%" />
</p>

---

## How It Works (3 Easy Steps)

<p align="center">
  <img src="docs/portable/demo.gif" alt="Lumira running from a USB drive: setup, finding a model on the computer, copying it, and making an image" width="100%" />
</p>

### 1. Download one file
Get the file for your system from the [Releases page](https://github.com/ursoalbo/Lumira-studio/releases), put it on your USB stick or in any folder, and open it. The guide for your system shows every step, with pictures.

| System | File | Guide |
| :--- | :--- | :--- |
| **Windows** | `Lumira-…-windows-x64.exe` | **[Windows guide](docs/WINDOWS.md)** |
| **Linux** | `Lumira-…-linux-x64.AppImage` or `.run` | **[Linux guide](docs/LINUX.md)** |
| **macOS** *(experimental)* | `Lumira-…-macos-arm64.zip` | **[macOS guide](docs/MACOS.md)** |

Lumira makes a `Lumira` folder next to that file and keeps everything in it, including its own Python. You don't need Python, Git or admin rights, and nothing is installed on the computer. The only things that must already be there are the graphics driver and a web browser.

### 2. Click `⚡ Setup`
Setup opens by itself the first time. Later, it's the glowing **`⚡ Setup`** button in the top bar.
- It installs the engine (**Python + ComfyUI + PyTorch**) into the Lumira folder.
- **🔎 Find on This Computer** looks for models that ComfyUI, Stability Matrix, LM Studio, Hugging Face and other apps already downloaded, so you don't download them again.
- Lumira automatically checks your **GPU**, **VRAM**, **RAM**, and **free disk space**.
- Pick **★ Recommended for This PC** (or **⚙ Custom Install** to choose your own models).
- Anything already downloaded is **skipped automatically**.

### 3. Create!
Type what you imagine, pick a ratio (**`1:1`**, **`3:4`**, **`4:3`**, **`9:16`**, **`16:9`**) and resolution (**`512`** up to **`2048 · 2K`**), and hit **`Generate`**.

### One stick for every computer

![One stick, three systems](docs/portable/one-stick.png)

1. Format the stick as **exFAT**. FAT32 can't hold the main models, and Windows and macOS don't both write to NTFS or ext4.
2. Put the Windows, Linux and macOS files on it, side by side. They share one `Lumira` folder.
3. In **`⚡ Setup → ⚙ Custom Install`**, tick the engines for the other systems. Any computer can prepare them for the rest.

Models, images, your library and settings are shared. Paths that only make sense on one computer are remembered for that computer only.

---

## What You Can Do Inside Lumira

| Feature | What it does for you |
| :--- | :--- |
| **✨ Draft 4× → High-Res** | Renders 4 fast previews in your chosen aspect ratio, lets you pick the winner, then renders it full-res with **Same Seed** or **I2I Lock**! |
| **👤 Asset Library** | Save **Characters**, **Scenes**, **Clothing**, **Items**, and **Environments** with tags, mix up to 4 references in the **Compose** tab, export/import library `.zip` packs, and clean references into studio cutouts. |
| **🎞 5× Character Sheet** | Create and queue 5 consistent angles (front, 3/4 left/right, side profile, full body) from a single character photo, and remake individual angles anytime. |
| **🔍 Offline Image → Prompt** | Drag & drop any image and click **Extract** — built-in **JoyCaption Beta One (4-bit, Uncensored)** writes a detailed prompt for you (or switch to lighter **Florence-2-large**). |
| **✨ Offline Prompt Enhancer** | Turns a short idea like *"knight in the rain"* into a rich, photorealistic prompt instantly — no internet or external API needed. |
| **⇄ Before / After Wipe Slider** | Drag a divider right over the preview to compare your reference image and generated result. |
| **🖌 Mask Brush & ↑ Upscale 2×** | Paint a mask over any area to edit, or upscale any image **2×** with **RealESRGAN**. |
| **↻ Variation & ✕ Clear** | Make a new image from your current prompt with a new random seed, or clear the stage. Clearing keeps the saved image. |
| **☑ Gallery Multi-Select** | Tick several images in the Gallery to favorite or delete them together. |
| **📂 Drag & Drop Prompt Recall** | Drop a Lumira PNG back onto the window to instantly restore its exact prompt, seed, steps, and CFG. |
| **💾 Truly Portable** | All models, caches, settings, and your Asset Library live inside one folder. Hit **Mirror to USB** or **Export Backup .zip** in Settings anytime. |

---

## System Requirements

| Component | Minimum | Recommended |
| :--- | :--- | :--- |
| **OS** | Windows 10 (64-bit), Linux with glibc 2.28+ (64-bit), or macOS 14 | Windows 11, a recent Linux, or the latest macOS |
| **GPU** | NVIDIA GTX 16 / RTX with 8 GB VRAM and driver 580+, an AMD Radeon card with ROCm *(Linux)*, Intel Arc *(Linux, experimental)*, or Apple M1 *(experimental)* | NVIDIA RTX 3060 12 GB or better |
| **RAM** | 16 GB | 32–64 GB |
| **Disk Space** | ~20 GB free | ~40 GB free (SSD recommended) |
| **USB stick** | exFAT | A USB 3 SSD: loading models from a slow stick takes minutes |

> **Tip:** Lumira uses your PC's own GPU memory efficiently (DynamicVRAM), so a **12 GB RTX 3060** runs the full **BF16** model cleanly (~30 seconds per `1024×1024` image in **Fast 8s** mode).

---

## Folder Structure

Everything stays neatly inside **one folder**:

```text
Lumira/
├── app/                    # Lightweight web UI, local server & Model Manager
├── engine/                 # ComfyUI, plus Python 3.13 + PyTorch for each system you use
├── models/                 # Diffusion models, encoders, VAE, LoRAs, JoyCaption, upscaler
├── library/                # Your saved Characters, Clothing, Items & Environments
├── settings/               # Your settings and presets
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
Yes! Use **Mirror to USB** in Settings, or copy the `Lumira` folder and the file you open it with. It works from any path or drive letter.

**How do I close it cleanly?**  
Click **`⏻ Quit`** in the top-right bar — it stops ComfyUI, cleans up temporary reference files, and frees all GPU memory. Closing the window does the same a few seconds later, once any running image, download or copy is done. Then you can eject the stick.

**Can I pause a download and continue later?**  
Yes. Click **Pause**, and start the download again when you want to continue. Diffusion models, encoders, LoRAs and the upscaler continue where they stopped. The image-to-prompt models (JoyCaption and Florence-2) come as several files: finished files are kept, and a file that was only half done starts again.

**Can Lumira open without showing my last image?**  
Yes. Turn on **Always start with an empty stage** in Settings and click **Save Settings**. Your images stay in the Gallery.

**Can I verify my installation?**  
Open **Settings → Diagnostics**. If something fails, the details are in `Lumira/logs/`.

**I already use the older version with `Install.bat`. Do I have to start over?**  
No. Put the new file inside your existing `Lumira` folder and open it. Your models, library and settings stay. `Start.bat` also keeps working.

**How do I build it myself?**  
`python packaging/build.py` on the system you want to build for. It needs Python 3.10+ and Rust.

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
