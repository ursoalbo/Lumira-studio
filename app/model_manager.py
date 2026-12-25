import hashlib
import json
import os
import shutil
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk
from urllib.request import Request, urlopen

BG = "#101217"
PANEL = "#171b23"
PANEL_ALT = "#1f2430"
BORDER = "#2c3342"
TEXT = "#e6eaf2"
MUTED = "#8d96aa"
ACCENT = "#5b8cff"
GREEN = "#2ecc71"
GREEN_DARK = "#1d8a4b"
RED_DARK = "#b53643"
AMBER = "#f5b041"


def format_gb(num_bytes: int) -> str:
    return f"{num_bytes / (1024**3):.2f} GB"


def sha256_file(path: Path, progress_cb=None) -> str:
    h = hashlib.sha256()
    total = path.stat().st_size
    read = 0
    with path.open("rb") as f:
        while True:
            chunk = f.read(8 * 1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
            read += len(chunk)
            if progress_cb and total > 0:
                progress_cb(min(100.0, (read / total) * 100.0))
    return h.hexdigest()


class ModelManagerWindow(tk.Toplevel):
    """
    Model Manager with:
      - Remote file size auto-detection (HTTP HEAD)
      - Per-row Download / Pause / Resume / Delete / Verify SHA-256
      - Recommended bundle download
      - Custom Hugging Face / direct URL downloader
    """

    def __init__(self, parent, models_dir: Path, catalog_file: Path):
        super().__init__(parent)
        self.parent = parent
        self.models_dir = models_dir
        self.catalog_file = catalog_file

        self.title("Model Manager — Portable Models")
        self.geometry("880x660")
        self.minsize(760, 520)
        self.configure(bg=BG)
        self.transient(parent)

        self.pause_flag = threading.Event()
        self.active_item_id: str | None = None
        self.downloading = False
        self.remote_sizes: dict[str, int] = {}

        header = tk.Frame(self, bg=PANEL, highlightbackground=BORDER, highlightthickness=1, padx=14, pady=10)
        header.pack(fill="x", padx=12, pady=(12, 8))
        tk.Label(header, text="Model Manager", font=("Segoe UI", 14, "bold"), fg=TEXT, bg=PANEL).pack(side="left")
        tk.Label(header, text=f"  {self.models_dir}", font=("Consolas", 8), fg=MUTED, bg=PANEL).pack(side="left", padx=(6, 0))
        tk.Button(header, text="Check Updates", command=self._check_updates, bg=PANEL_ALT, fg=TEXT, relief="flat", padx=10, pady=4, cursor="hand2").pack(side="right", padx=(6, 0))
        tk.Button(header, text="Check Remote Sizes", command=self._probe_remote_sizes, bg=PANEL_ALT, fg=TEXT, relief="flat", padx=10, pady=4, cursor="hand2").pack(side="right", padx=(6, 0))
        tk.Button(header, text="Open Models Folder", command=lambda: os.startfile(str(self.models_dir)), bg=PANEL_ALT, fg=TEXT, relief="flat", padx=10, pady=4, cursor="hand2").pack(side="right")

        # Progress strip
        prog_frame = tk.Frame(self, bg=PANEL, highlightbackground=BORDER, highlightthickness=1, padx=12, pady=8)
        prog_frame.pack(fill="x", padx=12, pady=(0, 8))
        self.prog_label = tk.StringVar(value="Idle. Select a model to download, resume, or verify SHA-256.")
        tk.Label(prog_frame, textvariable=self.prog_label, font=("Segoe UI", 9), fg=TEXT, bg=PANEL).pack(anchor="w")
        bar_row = tk.Frame(prog_frame, bg=PANEL)
        bar_row.pack(fill="x", pady=(4, 0))
        self.progress = ttk.Progressbar(bar_row, mode="determinate", maximum=100)
        self.progress.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.pause_btn = tk.Button(bar_row, text="Pause", command=self._pause, bg=RED_DARK, fg=TEXT, relief="flat", padx=12, pady=2, state="disabled")
        self.pause_btn.pack(side="right")

        # Scrollable list
        wrap = tk.Frame(self, bg=BG)
        wrap.pack(fill="both", expand=True, padx=12, pady=(0, 8))
        self.canvas = tk.Canvas(wrap, bg=BG, highlightthickness=0)
        vsb = tk.Scrollbar(wrap, orient="vertical", command=self.canvas.yview)
        self.list_frame = tk.Frame(self.canvas, bg=BG)
        self.list_frame.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.create_window((0, 0), window=self.list_frame, anchor="nw")
        self.canvas.configure(yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)

        # Bottom controls
        custom = tk.Frame(self, bg=PANEL, highlightbackground=BORDER, highlightthickness=1, padx=12, pady=8)
        custom.pack(fill="x", padx=12, pady=(0, 12))

        top_c = tk.Frame(custom, bg=PANEL)
        top_c.pack(fill="x", pady=(0, 6))
        tk.Button(
            top_c,
            text="⬇ Download Recommended Bundle (BF16 + w4a8 + VAE + 8-step Turbo)",
            command=self._download_recommended,
            bg=GREEN_DARK,
            fg=TEXT,
            font=("Segoe UI", 9, "bold"),
            relief="flat",
            padx=12,
            pady=5,
            cursor="hand2",
        ).pack(side="left")

        tk.Label(custom, text="Custom Hugging Face / Direct Download URL:", font=("Segoe UI", 8, "bold"), fg=MUTED, bg=PANEL).pack(anchor="w")
        c_row = tk.Frame(custom, bg=PANEL)
        c_row.pack(fill="x", pady=(3, 0))
        self.custom_url = tk.StringVar()
        self.custom_cat = tk.StringVar(value="diffusion_models")
        self.custom_name = tk.StringVar()
        tk.Entry(c_row, textvariable=self.custom_url, bg=PANEL_ALT, fg=TEXT, insertbackground=TEXT, relief="flat").pack(side="left", fill="x", expand=True, padx=(0, 6))
        ttk.Combobox(c_row, textvariable=self.custom_cat, values=["diffusion_models", "text_encoders", "vae", "loras"], width=16, state="readonly").pack(side="left", padx=(0, 6))
        tk.Entry(c_row, textvariable=self.custom_name, width=22, bg=PANEL_ALT, fg=TEXT, insertbackground=TEXT, relief="flat").pack(side="left", padx=(0, 6))
        tk.Button(c_row, text="Download URL", command=self._download_custom, bg=ACCENT, fg="#fff", relief="flat", padx=10, pady=3, cursor="hand2").pack(side="right")
        tk.Label(custom, text="Leave filename blank to auto-detect from URL. Partial downloads are saved as .part for resume.", font=("Segoe UI", 7), fg=MUTED, bg=PANEL).pack(anchor="w", pady=(2, 0))

        self.refresh_list()

    def _load_catalog(self) -> dict:
        if self.catalog_file.exists():
            try:
                return json.loads(self.catalog_file.read_text(encoding="utf-8"))
            except Exception:
                pass
        return {}

    def refresh_list(self):
        for w in self.list_frame.winfo_children():
            w.destroy()
        catalog = self._load_catalog()
        titles = {
            "diffusion_models": "Diffusion Models (Transformers)",
            "text_encoders": "Text Encoders",
            "vae": "VAE",
            "loras": "Turbo LoRAs",
        }
        for cat in ("diffusion_models", "text_encoders", "vae", "loras"):
            items = catalog.get(cat) or []
            if not items:
                continue
            tk.Label(self.list_frame, text=titles.get(cat, cat), font=("Segoe UI", 10, "bold"), fg=ACCENT, bg=BG).pack(anchor="w", pady=(8, 4))
            for item in items:
                self._add_row(item)
        if hasattr(self.parent, "refresh_model_dropdowns"):
            self.parent.refresh_model_dropdowns()

    def _add_row(self, item: dict):
        dest = self.models_dir / item["category"] / item["filename"]
        part = dest.with_suffix(dest.suffix + ".part")
        installed = dest.exists() and dest.stat().st_size > 1024 * 1024
        has_partial = (not installed) and part.exists() and part.stat().st_size > 0

        row = tk.Frame(self.list_frame, bg=PANEL, highlightbackground=BORDER, highlightthickness=1, padx=10, pady=8)
        row.pack(fill="x", pady=3, ipadx=2)

        info = tk.Frame(row, bg=PANEL)
        info.pack(side="left", fill="x", expand=True)

        if installed:
            badge, badge_color = "✓ Installed", GREEN
            size_txt = format_gb(dest.stat().st_size)
        elif has_partial:
            badge, badge_color = "⏸ Paused", AMBER
            size_txt = f"{format_gb(part.stat().st_size)} partial"
        else:
            badge, badge_color = "Not downloaded", MUTED
            rem = self.remote_sizes.get(item.get("id", item["filename"]))
            size_txt = format_gb(rem) if rem else f"~{item.get('size_gb', '?')} GB"

        title_row = tk.Frame(info, bg=PANEL)
        title_row.pack(anchor="w")
        tk.Label(title_row, text=item["name"], font=("Segoe UI", 9, "bold"), fg=TEXT, bg=PANEL).pack(side="left")
        tk.Label(title_row, text=f"  [{badge} • {size_txt}]", font=("Consolas", 8), fg=badge_color, bg=PANEL).pack(side="left")

        tk.Label(info, text=item.get("description", ""), font=("Segoe UI", 8), fg=MUTED, bg=PANEL, wraplength=520, justify="left").pack(anchor="w", pady=(2, 0))
        tk.Label(info, text=f"File: {item['category']}/{item['filename']}", font=("Consolas", 7), fg="#6e778b", bg=PANEL).pack(anchor="w")

        actions = tk.Frame(row, bg=PANEL)
        actions.pack(side="right", padx=(10, 0))
        if installed:
            tk.Button(actions, text="Verify SHA", command=lambda d=dest, it=item: self._verify_sha(d, it), bg=PANEL_ALT, fg=TEXT, relief="flat", padx=8, pady=4, cursor="hand2").pack(side="left", padx=(0, 4))
            tk.Button(actions, text="Delete", command=lambda d=dest, n=item["name"]: self._delete_file(d, n), bg=RED_DARK, fg=TEXT, relief="flat", padx=9, pady=4, cursor="hand2").pack(side="left")
        elif has_partial:
            tk.Button(actions, text="Resume", command=lambda it=item: self._start_download_queue([it]), bg=GREEN_DARK, fg=TEXT, relief="flat", padx=9, pady=4, cursor="hand2").pack(side="left", padx=(0, 4))
            tk.Button(actions, text="Discard", command=lambda p=part: (p.unlink(missing_ok=True), self.refresh_list()), bg=RED_DARK, fg=TEXT, relief="flat", padx=8, pady=4, cursor="hand2").pack(side="left")
        else:
            tk.Button(actions, text="Download", command=lambda it=item: self._start_download_queue([it]), bg=ACCENT, fg="#fff", relief="flat", padx=10, pady=4, cursor="hand2").pack(side="left")

    def _check_updates(self):
        self.prog_label.set("Checking Hugging Face for newer Qwen-Image Omni releases...")

        def worker():
            try:
                url = "https://huggingface.co/api/models/chatrlabs/Qwen-Image-2.1-Uncensored-Omni-Quantized/tree/main"
                req = Request(url, headers={"User-Agent": "Qwen-Image-Studio-Portable/1.0"})
                with urlopen(req, timeout=15) as resp:
                    items = json.loads(resp.read().decode("utf-8", errors="replace"))
                omni_dirs = sorted([it["path"] for it in items if it.get("type") == "directory" and it.get("path", "").startswith("omni_v")])
                latest = omni_dirs[-1] if omni_dirs else "unknown"
                msg = f"Releases found on Hugging Face:\n{', '.join(omni_dirs) or 'none'}\n\nLatest folder: {latest}\n(Your catalog currently targets: omni_v0.2)"
                self.after(0, lambda: (self.prog_label.set(f"Update check complete. Latest: {latest}"), messagebox.showinfo("Model Updates", msg)))
            except Exception as exc:
                self.after(0, lambda e=exc: (self.prog_label.set(f"Update check failed: {e}"), messagebox.showwarning("Update Check Failed", str(e))))

        threading.Thread(target=worker, daemon=True).start()

    def _probe_remote_sizes(self):
        catalog = self._load_catalog()
        items = [it for cat in catalog.values() for it in cat if it.get("url")]
        self.prog_label.set("Checking remote file sizes on Hugging Face...")

        def worker():
            found = 0
            for it in items:
                try:
                    req = Request(it["url"], method="HEAD", headers={"User-Agent": "Qwen-Image-Studio-Portable/1.0"})
                    with urlopen(req, timeout=8) as resp:
                        cl = resp.headers.get("Content-Length")
                        if cl and cl.isdigit():
                            self.remote_sizes[it.get("id", it["filename"])] = int(cl)
                            found += 1
                except Exception:
                    pass
            self.after(0, lambda: (self.prog_label.set(f"Updated remote sizes for {found}/{len(items)} models."), self.refresh_list()))

        threading.Thread(target=worker, daemon=True).start()

    def _verify_sha(self, path: Path, item: dict):
        expected = (item.get("sha256") or "").strip().lower()
        self.prog_label.set(f"Calculating SHA-256 for {path.name}...")
        self.progress.configure(value=0)

        def worker():
            try:
                digest = sha256_file(path, lambda p: self.after(0, lambda v=p: self.progress.configure(value=v)))
                if expected:
                    ok = digest.lower() == expected
                    msg = f"SHA-256 MATCH ✓\n{path.name}\n{digest}" if ok else f"SHA-256 MISMATCH ✗\nExpected: {expected}\nActual:   {digest}"
                    self.after(0, lambda: (self.prog_label.set("SHA-256 verified OK." if ok else "SHA-256 mismatch!"), messagebox.showinfo("SHA-256 Verification", msg) if ok else messagebox.showerror("SHA-256 Mismatch", msg)))
                else:
                    self.after(0, lambda: (self.prog_label.set(f"SHA-256: {digest[:16]}..."), messagebox.showinfo("SHA-256 Checksum", f"{path.name}\n\nSHA-256:\n{digest}")))
            except Exception as exc:
                self.after(0, lambda e=exc: self.prog_label.set(f"SHA-256 error: {e}"))

        threading.Thread(target=worker, daemon=True).start()

    def _delete_file(self, path: Path, name: str):
        if messagebox.askyesno("Delete Model", f"Delete '{name}' from portable folder?\n\n{path}"):
            try:
                path.unlink(missing_ok=True)
                self.refresh_list()
            except Exception as exc:
                messagebox.showerror("Delete Error", str(exc))

    def _pause(self):
        self.pause_flag.set()
        self.prog_label.set("Pausing download (progress kept in .part file)...")

    def _download_recommended(self):
        catalog = self._load_catalog()
        rec_ids = {"omni-v0.2-bf16", "qwen3vl-8b-w4a8", "qwen21-vae-bf16", "omni-v0.2-turbo-8step"}
        queue_items = []
        for cat_items in catalog.values():
            for it in cat_items:
                if it.get("id") in rec_ids:
                    dest = self.models_dir / it["category"] / it["filename"]
                    if not (dest.exists() and dest.stat().st_size > 1024 * 1024):
                        queue_items.append(it)
        if not queue_items:
            messagebox.showinfo("Models", "All recommended models are already installed!")
            return
        self._start_download_queue(queue_items)

    def _download_custom(self):
        url = self.custom_url.get().strip()
        if not url.startswith("http"):
            messagebox.showwarning("Invalid URL", "Please enter a valid http/https download URL.")
            return
        cat = self.custom_cat.get().strip() or "diffusion_models"
        fname = self.custom_name.get().strip() or url.split("?")[0].rstrip("/").split("/")[-1]
        if not fname:
            messagebox.showwarning("Filename Required", "Could not detect filename from URL.")
            return
        self._start_download_queue([{"id": fname, "name": fname, "filename": fname, "category": cat, "url": url, "size_gb": "?"}])

    def _start_download_queue(self, items: list[dict]):
        if self.downloading:
            messagebox.showinfo("Busy", "A download is already running.")
            return
        # Free disk space pre-check (#15)
        try:
            free_gb = shutil.disk_usage(str(self.models_dir)).free / (1024**3)
            need_gb = sum(float(it.get("size_gb") or 0) for it in items if isinstance(it.get("size_gb"), (int, float)))
            if need_gb > 0 and free_gb < need_gb + 1.0:
                if not messagebox.askyesno(
                    "Low Disk Space",
                    f"Required: ~{need_gb:.2f} GB\nAvailable on portable drive: {free_gb:.2f} GB\n\nContinue anyway?",
                ):
                    return
        except Exception:
            pass

        self.downloading = True
        self.pause_flag.clear()
        self.pause_btn.configure(state="normal")

        def worker():
            try:
                for idx, item in enumerate(items, 1):
                    if self.pause_flag.is_set():
                        break
                    self.active_item_id = item.get("id", item["filename"])
                    self._download_one(item, idx, len(items))
                if self.pause_flag.is_set():
                    self.after(0, lambda: self.prog_label.set("Paused. Click 'Resume' to continue from where it stopped."))
                else:
                    self.after(0, lambda: (self.progress.configure(value=100), self.prog_label.set("All downloads completed!")))
                self.after(0, self.refresh_list)
            except Exception as exc:
                self.after(0, lambda e=exc: self.prog_label.set(f"Download error: {e}"))
            finally:
                self.downloading = False
                self.active_item_id = None
                self.after(0, lambda: self.pause_btn.configure(state="disabled"))

        threading.Thread(target=worker, daemon=True).start()

    def _download_one(self, item: dict, idx: int, total_items: int):
        dest_dir = self.models_dir / item["category"]
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / item["filename"]
        part = dest.with_suffix(dest.suffix + ".part")

        last_err = None
        for attempt in range(1, 4):
            if self.pause_flag.is_set():
                return
            try:
                existing = part.stat().st_size if part.exists() else 0
                headers = {"User-Agent": "Qwen-Image-Studio-Portable/1.0"}
                if existing > 0:
                    headers["Range"] = f"bytes={existing}-"

                req = Request(item["url"], headers=headers)
                with urlopen(req, timeout=45) as resp:
                    status = getattr(resp, "status", 200)
                    if existing > 0 and status == 200:
                        existing = 0
                    cl = resp.headers.get("Content-Length")
                    total_size = existing + int(cl) if cl and cl.isdigit() else 0
                    mode = "ab" if existing > 0 else "wb"
                    downloaded = existing
                    t0 = time.perf_counter()
                    last_ui = 0.0

                    with part.open(mode) as f:
                        while True:
                            if self.pause_flag.is_set():
                                return
                            chunk = resp.read(1024 * 1024)
                            if not chunk:
                                break
                            f.write(chunk)
                            downloaded += len(chunk)
                            now = time.perf_counter()
                            if now - last_ui >= 0.25:
                                last_ui = now
                                speed = (downloaded - existing) / max(0.001, now - t0) / (1024 * 1024)
                                if total_size > 0:
                                    pct = min(100.0, (downloaded / total_size) * 100.0)
                                    txt = f"[{idx}/{total_items}] {item['filename']}  •  {format_gb(downloaded)} / {format_gb(total_size)} ({pct:.1f}%)  •  {speed:.1f} MB/s"
                                else:
                                    pct = 0.0
                                    txt = f"[{idx}/{total_items}] {item['filename']}  •  {format_gb(downloaded)}  •  {speed:.1f} MB/s"
                                self.after(0, lambda p=pct, t=txt: (self.progress.configure(value=p), self.prog_label.set(t)))
                last_err = None
                break
            except Exception as exc:
                last_err = exc
                if attempt < 3 and not self.pause_flag.is_set():
                    self.after(0, lambda a=attempt, fn=item["filename"]: self.prog_label.set(f"Retrying {fn} (attempt {a + 1}/3)..."))
                    time.sleep(2 * attempt)
        if last_err is not None:
            raise last_err

        os.replace(part, dest)

        expected = (item.get("sha256") or "").strip().lower()
        if expected:
            self.after(0, lambda fn=item["filename"]: self.prog_label.set(f"Verifying SHA-256 for {fn}..."))
            digest = sha256_file(dest)
            if digest.lower() != expected:
                raise RuntimeError(f"SHA-256 mismatch for {item['filename']}!")
