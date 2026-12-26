# Lumira on Windows

[Main page](../README.md) · **Windows** · [Linux](LINUX.md) · [macOS](MACOS.md)

![Lumira on Windows](portable/windows.png)

## What you need

- Windows 10 or 11, 64-bit.
- An NVIDIA card: GTX 16 or RTX, with 8 GB of video memory or more. 12 GB or more is better.
- NVIDIA driver **580 or newer**. Lumira tells you if yours is too old.
- About 40 GB free for the engine and the recommended models.
- If you use a USB stick: format it as **exFAT**. FAT32 can't hold the main model.

You don't need Python, Git or admin rights. AMD and Intel cards, and GTX 10 and older, are not supported.

## Start it the first time

1. Download `Lumira-…-windows-x64.exe` from the [Releases page](https://github.com/ursoalbo/Lumira-studio/releases).
2. Put it on your stick, or in a folder near the top of a drive, such as `D:\Lumira`. Windows can't handle very long paths, so Lumira stops with a message if the folder is too deep.
3. Double-click it. Windows may show a blue **SmartScreen** window, because the file isn't signed: click **More info**, then **Run anyway**.
4. Lumira makes a `Lumira` folder next to the file, unpacks itself and opens **Setup**.

![Setup on Windows](portable/windows-setup.png)

5. Click **🔎 Find on This Computer** if you already use ComfyUI, Stability Matrix, LM Studio or a similar app. Models you already have don't need downloading again.
6. Click **Set Up**. It installs the engine first, then downloads the models. You can pause and continue later. The image-to-prompt model comes as several files, and a file that was only half done when you paused starts again.
7. Type a prompt and click **Generate**. The first image takes longer, because the models have to load from the drive.

## I already use Lumira with Install.bat

Put the new `.exe` inside your existing `Lumira` folder, next to `Start.bat`, and open it. Your models, library, settings and engine are used as they are. `Install.bat` and `Start.bat` still work. If you got Lumira with `git clone`, run `git pull` first: Lumira never overwrites the app in a Git folder.

If you add an engine for Linux or macOS later, Lumira installs its new Windows engine at the same time.

## Work with your images

- **↻ Variation** makes a new image from your current prompt and settings, with a new random seed.
- **✕ Clear** empties the stage. The saved image stays in the Gallery.
- **Gallery:** tick several images, then click **★ Favorite Selected** or **🗑 Delete Selected**. Deleting removes the files from your output folder, and you can't undo it.
- **Settings → Always start with an empty stage** hides your last image when Lumira opens. Click **Save Settings** after ticking it.

![Two images selected in the Gallery](portable/gallery.png)

## Where things are

| Folder | What's in it |
| :--- | :--- |
| `Lumira\output` | Your images, unless you chose another folder |
| `Lumira\models` | Models |
| `Lumira\library` | Your characters, clothing, items and environments |
| `Lumira\settings` | Settings and presets |
| `Lumira\engine\windows-x64` | The Windows engine, with its own Python |
| `Lumira\logs` | Logs, for when something goes wrong |

## Update, move and remove

- **Update:** download the new `.exe`, replace the old one and open it. Your files stay.
- **Move:** close Lumira, then copy the `Lumira` folder together with the `.exe`. Or use **Settings → Mirror to USB**. A different drive letter is fine.
- **Eject:** click **⏻ Quit**, wait a few seconds, then eject the stick.
- **Remove:** delete the `.exe` and the `Lumira` folder.

## If something goes wrong

| What you see | What to do |
| :--- | :--- |
| "No NVIDIA graphics card was found" | Install the NVIDIA driver, then restart the computer. |
| "The NVIDIA driver on this computer is …" | Update to driver 580 or newer. |
| "This folder's path is too long for Windows" | Move Lumira closer to the top of the drive. |
| "This drive is FAT32" | Copy your files off it, format it as exFAT, and start again. |
| "Not enough free video memory" | Close games and other AI apps, then try again. |
| The antivirus blocks or removes the file | The file isn't signed, so this can happen. Compare it with `SHA256SUMS.txt` on the Releases page before you allow it. |
| The window is gone but Lumira still runs | Double-click the `.exe` again and the window comes back. |
| Anything else | Look in `Lumira\logs`: `lumira.log` for the app, `engine-setup.log` for the installation, `backend.log` for ComfyUI. |
