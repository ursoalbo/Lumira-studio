# Lumira on macOS (experimental)

[Main page](../README.md) · [Windows](WINDOWS.md) · [Linux](LINUX.md) · **macOS**

![Lumira on macOS](portable/macos.png)

**Experimental** means this: on a real Mac we tested that Lumira opens, installs its engine, sees Apple's graphics chip and starts ComfyUI. Nobody has made an image with it on a Mac yet. If you try it, please [tell us how it went](https://github.com/ursoalbo/Lumira-studio/issues).

## What you need

- A Mac with Apple Silicon (M1 or newer). Intel Macs are not supported.
- macOS 14 or newer.
- As much memory as possible: the graphics chip shares it with everything else.
- About 25 GB free for the engine and the recommended models.
- If you use a USB stick that should also work on Windows and Linux: format it as **exFAT** in Disk Utility.

You don't need Python, Git, Homebrew or Xcode.

## Start it the first time

1. Download `Lumira-…-macos-arm64.zip` from the [Releases page](https://github.com/ursoalbo/Lumira-studio/releases) and double-click it to unzip.
2. **Use Finder to move `Lumira` to your stick or to a folder of its own.** Don't skip this: macOS runs freshly downloaded apps from a hidden temporary place, and Lumira couldn't keep its files next to itself there.
3. Open it. macOS says it can't check the app, because it isn't signed with an Apple developer account. Click **Done**.
4. Open **System Settings → Privacy & Security**, scroll down, and click **Open Anyway** next to Lumira. You only do this once per Mac.
5. Lumira makes a `Lumira` folder next to the app, unpacks itself and opens **Setup**.

![Setup on macOS](portable/macos-setup.png)

6. Click **🔎 Find on This Computer** if you already use ComfyUI, Stability Matrix, LM Studio or a similar app. macOS may ask whether Lumira can look in some folders.
7. Click **Set Up**. It installs the engine first, then downloads the models. You can pause and continue later. The image-to-prompt model comes as several files, and a file that was only half done when you paused starts again.

Lumira opens in its own window if Chrome, Edge, Brave or Chromium is installed. Otherwise it opens as a tab in Safari.

## What is different on a Mac

- Setup picks other models: the INT8 versions, because the smallest text encoder doesn't run on Apple's chips.
- For reading images it picks Florence-2 instead of JoyCaption.
- Expect it to be much slower than an NVIDIA card.
- Lumira has no Dock icon. Close it with **⏻ Quit** in its window.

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
| `Lumira/engine/macos-arm64` | The macOS engine, with its own Python |
| `Lumira/logs` | Logs, for when something goes wrong |

While Lumira is open, the browser window keeps a temporary profile in your Mac's temp folder. exFAT can't hold one. It is deleted when Lumira quits.

## Update, move and remove

- **Update:** download the new zip, replace the app and open it. Your files stay.
- **Move:** quit Lumira, then copy the `Lumira` folder together with the app. Or use **Settings → Mirror to USB**.
- **Eject:** click **⏻ Quit**, wait a few seconds, then eject the stick.
- **Remove:** delete the app and the `Lumira` folder.

## If something goes wrong

| What you see | What to do |
| :--- | :--- |
| "macOS opened Lumira from a temporary place" | Move the app to another folder with Finder, then open it from there. |
| "Lumira is damaged" or it can't be checked | Follow step 4. If there is no **Open Anyway** button, open the app once more and look again. |
| "Lumira needs a Mac with Apple Silicon" | This is an Intel Mac, which can't run the engine. |
| "This drive is FAT32" | Copy your files off it, format it as exFAT, and start again. |
| The window is gone but Lumira still runs | Open the app again and the window comes back. |
| Anything else | Look in `Lumira/logs`: `lumira.log` for the app, `engine-setup.log` for the installation, `backend.log` for ComfyUI. |
