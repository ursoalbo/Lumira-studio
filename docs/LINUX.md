# Lumira on Linux

[Main page](../README.md) · [Windows](WINDOWS.md) · **Linux** · [macOS](MACOS.md)

![Lumira on Linux](portable/linux.png)

## What you need

- 64-bit Linux (x86_64) with glibc 2.28 or newer. Lumira was started on clean copies of Debian 11, Ubuntu 24.04 and Fedora 43. Images were made on Arch.
- An NVIDIA card: GTX 16 or RTX, with 8 GB of video memory or more. 12 GB or more is better.
- **OR** an AMD Radeon card (RX 6000/7000 series or newer) with **ROCm** installed — Lumira auto-detects it (skipping integrated Ryzen iGPUs when a discrete card is present), selects `linux-x64-rocm`, sets `HSA_OVERRIDE_GFX_VERSION` automatically for consumer RDNA2/RDNA3 targets (`gfx1031`/`1032`/`1034`/`1101`/`1102`), enables `--use-pytorch-cross-attention` (plus `--lowvram` for ≤8 GB VRAM), and defaults to **Florence-2-large** for captioning.
- **OR** (experimental) an Intel Arc GPU with `xpu-smi` (`linux-x64-xpu`).
- *Note:* Run `sh app/locks/lock.sh` with `uv` installed to generate the SHA-256 `.lock` files for `linux-x64-rocm` and `linux-x64-xpu` before first install.
- The NVIDIA driver from your distribution, version **580 or newer**.
- About 40 GB free for the engine and the recommended models.
- If you use a USB stick: format it as **exFAT**. FAT32 can't hold the main model.

You don't need Python, Git, a compiler or root. AMD and Intel cards, and GTX 10 and older, are not supported.

## AppImage or .run?

It's the same app in both.

| File | Choose it if |
| :--- | :--- |
| `.AppImage` | You want one file to double-click. It needs FUSE, which most desktops have. |
| `.run` | You don't have FUSE, or you like the terminal. It unpacks one program into the `Lumira` folder and starts it. |

## Start it the first time

1. Download the file from the [Releases page](https://github.com/ursoalbo/Lumira-studio/releases) and put it on your stick or in any folder.
2. Make it executable. On an exFAT stick you can usually skip this, because every file there is executable already.
   ```sh
   chmod +x Lumira-*
   ```
3. Double-click it, or run it:
   ```sh
   ./Lumira-*-linux-x64.AppImage
   ```
4. Lumira makes a `Lumira` folder next to the file, unpacks itself and opens **Setup**.

![Setup on Linux](portable/setup.png)

5. Click **🔎 Find on This Computer** if you already use ComfyUI, Stability Matrix, LM Studio or a similar app. Models you already have don't need downloading again.
6. Click **Set Up** or **Download Missing**. The engine is installed first, then the models. You can pause and continue later. The image-to-prompt model comes as several files, and a file that was only half done when you paused starts again.
7. Type a prompt and click **Generate**. The first image takes longer, because the models have to load from the drive.

Lumira opens in its own window if Chromium, Chrome, Edge or Brave is installed. Otherwise it opens as a tab in your browser.

### Options of the .run file

```sh
./Lumira-*.run --dir /path/to/folder   # put the Lumira folder somewhere else
./Lumira-*.run --extract               # only unpack, don't start
./Lumira-*.run --help
```

## Work with your images

- **↻ Variation** makes a new image from your current prompt and settings, with a new random seed.
- **✕ Clear** empties the stage. The saved image stays in the Gallery.
- **Gallery:** tick several images, then click **★ Favorite Selected** or **🗑 Delete Selected**. Deleting removes the files from your output folder, and you can't undo it.
- **Settings → Always start with an empty stage** hides your last image when Lumira opens. Click **Save Settings** after ticking it.

![Two images selected in the Gallery](portable/gallery.png)

## Where things are

| Folder | What's in it |
| :--- | :--- |
| `Lumira/output` | Your images, unless you chose another folder |
| `Lumira/models` | Models |
| `Lumira/library` | Your characters, clothing, items and environments |
| `Lumira/settings` | Settings and presets |
| `Lumira/engine/linux-x64` | The Linux engine, with its own Python |
| `Lumira/logs` | Logs, for when something goes wrong |

While Lumira is open, the browser window keeps a temporary profile in your session's temp folder. exFAT can't hold one. It is deleted when Lumira quits.

## Update, move and remove

- **Update:** download the new file, replace the old one and open it. Your files stay. App managers can do it for you, see below.
- **Move:** close Lumira, then copy the `Lumira` folder together with the file you open it with. Or use **Settings → Mirror to USB**.
- **Unmount:** click **⏻ Quit**, wait a few seconds, then unmount the stick.
- **Remove:** delete the file and the `Lumira` folder.

## Use it with Gear Lever or another app manager

From version 1.1.1 on, the AppImage tells app managers its name, version, description and icon, and where to look for updates. In [Gear Lever](https://github.com/mijorus/gearlever), the GitHub update settings are filled in already.

Gear Lever moves the AppImage to its own folder, usually `~/AppImages`. Lumira keeps its files next to the AppImage, so:

- The `Lumira` folder, with all models, ends up in `~/AppImages/Lumira`. Make sure that drive has enough space.
- If you already have a `Lumira` folder, quit Lumira and move that folder there too, or Setup starts from the beginning.
- Quit Lumira before you update it.
- Removing the app in Gear Lever doesn't delete the `Lumira` folder.

For a USB stick, don't use an app manager: keep the AppImage on the stick.

If you added 1.1.0 to Gear Lever, download the newer version once yourself. 1.1.0 doesn't have the update settings yet.

## If something goes wrong

| What you see | What to do |
| :--- | :--- |
| The AppImage doesn't start, or mentions FUSE | Use the `.run` file, or start it with `./Lumira-*.AppImage --appimage-extract-and-run`. |
| "Permission denied" | Run `chmod +x` on the file. If it's on a stick, the stick may be mounted with `noexec`: mount it again without that option. |
| "No NVIDIA graphics card was found" | Check that `nvidia-smi` works in a terminal. If not, install your distribution's NVIDIA driver. |
| "The NVIDIA driver on this computer is …" | Update to driver 580 or newer. |
| "This drive is FAT32" | Copy your files off it, format it as exFAT, and start again. |
| "Not enough free video memory" | Close games and other AI apps, then try again. |
| The window is gone but Lumira still runs | Open the file again and the window comes back. |
| Anything else | Look in `Lumira/logs`: `lumira.log` for the app, `engine-setup.log` for the installation, `backend.log` for ComfyUI. |
