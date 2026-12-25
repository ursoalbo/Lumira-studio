import base64
import hashlib
import json
import os
import socket
import struct
import sys
import threading
import time
import tkinter as tk
import traceback
from io import BytesIO
from pathlib import Path
from tkinter import messagebox

try:
    from PIL import Image, ImageTk
    HAS_PIL = True
except Exception:
    HAS_PIL = False

BG = "#0d1016"
PANEL = "#161a24"
PANEL_ALT = "#1f2533"
BORDER = "#2b3345"
TEXT = "#eef2f9"
MUTED = "#929db4"
ACCENT = "#5b8cff"


class ToolTip:
    """Crisp dark hover tooltip with short delay and clean wrapping."""

    def __init__(self, widget: tk.Misc, text: str, delay_ms: int = 350, wraplength: int = 280):
        self.widget = widget
        self.text = text
        self.delay_ms = delay_ms
        self.wraplength = wraplength
        self._after_id = None
        self._win = None
        widget.bind("<Enter>", self._schedule, add="+")
        widget.bind("<Leave>", self._hide, add="+")
        widget.bind("<ButtonPress>", self._hide, add="+")
        widget.bind("<Destroy>", self._hide, add="+")

    def _schedule(self, _event=None):
        self._cancel()
        self._after_id = self.widget.after(self.delay_ms, self._show)

    def _cancel(self):
        if self._after_id is not None:
            try:
                self.widget.after_cancel(self._after_id)
            except Exception:
                pass
            self._after_id = None

    def _show(self):
        if self._win is not None or not self.text:
            return
        try:
            x = self.widget.winfo_rootx() + 14
            y = self.widget.winfo_rooty() + self.widget.winfo_height() + 6
        except Exception:
            return
        tw = tk.Toplevel(self.widget)
        tw.wm_overrideredirect(True)
        tw.attributes("-topmost", True)
        tw.configure(bg=BORDER)
        lbl = tk.Label(
            tw,
            text=self.text,
            justify="left",
            wraplength=self.wraplength,
            bg="#1b2130",
            fg=TEXT,
            font=("Segoe UI", 8),
            padx=9,
            pady=6,
            relief="flat",
        )
        lbl.pack(padx=1, pady=1)
        tw.update_idletasks()
        # Keep tooltip inside screen bounds
        sw = tw.winfo_screenwidth()
        sh = tw.winfo_screenheight()
        ww = tw.winfo_reqwidth()
        wh = tw.winfo_reqheight()
        if x + ww > sw - 8:
            x = max(8, sw - ww - 8)
        if y + wh > sh - 8:
            y = max(8, self.widget.winfo_rooty() - wh - 6)
        tw.wm_geometry(f"+{x}+{y}")
        self._win = tw

    def _hide(self, _event=None):
        self._cancel()
        if self._win is not None:
            try:
                self._win.destroy()
            except Exception:
                pass
            self._win = None


def add_tooltip(widget: tk.Misc, text: str) -> tk.Misc:
    ToolTip(widget, text)
    return widget


def install_crash_logger(log_path: Path):
    """Captures unhandled exceptions and thread exceptions to logs/studio_crash.log."""
    log_path.parent.mkdir(parents=True, exist_ok=True)

    def write_tb(prefix: str, exc_type, exc_value, exc_tb):
        ts = time.strftime("%Y-%m-%d %H:%M:%S")
        msg = f"\n[{ts}] {prefix}\n" + "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
        try:
            with log_path.open("a", encoding="utf-8", errors="replace") as f:
                f.write(msg)
        except Exception:
            pass

    def excepthook(exc_type, exc_value, exc_tb):
        write_tb("UNHANDLED EXCEPTION", exc_type, exc_value, exc_tb)
        try:
            messagebox.showerror("Studio Error", f"{exc_type.__name__}: {exc_value}\n\nDetails saved to:\n{log_path}")
        except Exception:
            pass

    def thread_hook(args):
        write_tb(f"THREAD EXCEPTION ({args.thread.name})", args.exc_type, args.exc_value, args.exc_traceback)

    sys.excepthook = excepthook
    threading.excepthook = thread_hook


def check_model_compatibility(unet_name: str, use_turbo: bool, gpu_info) -> list[str]:
    """Pre-flight warnings for known GPU/quant/LoRA incompatibilities."""
    warnings = []
    low = unet_name.lower()
    gpu_name = (gpu_info[4] if gpu_info and len(gpu_info) >= 5 else "").lower()
    vram_total = gpu_info[1] if gpu_info and len(gpu_info) >= 2 else 0
    vram_used = gpu_info[0] if gpu_info and len(gpu_info) >= 1 else 0
    vram_free = vram_total - vram_used if vram_total > 0 else 0

    if use_turbo and ("fp8" in low or "int8" in low or "nvfp4" in low):
        warnings.append(
            f"'{unet_name}' uses fused MLP layers. Turbo LoRA may skip 64 layers in bypass mode — BF16 is strongly recommended for Turbo."
        )
    if ("fp8" in low) and any(k in gpu_name for k in ("3060", "3070", "3080", "3090", "2060", "2070", "2080", "gtx")):
        warnings.append(
            f"'{unet_name}' is FP8, which can produce NaN/black images on Ampere/older GPUs ({gpu_info[4]}). Use BF16 instead."
        )
    if vram_total > 0 and vram_free < 4500:
        warnings.append(
            f"Only {vram_free} MiB VRAM currently free (of {vram_total} MiB). Close other GPU apps (e.g. Strata) if generation slows or fails."
        )
    return warnings


def folder_size_bytes(path: Path) -> int:
    if not path.exists():
        return 0
    total = 0
    for root, _, files in os.walk(path):
        for fn in files:
            try:
                total += os.path.getsize(os.path.join(root, fn))
            except OSError:
                pass
    return total


class ZoomImageWindow(tk.Toplevel):
    """Full-resolution image viewer with mouse-wheel zoom and drag-to-pan."""

    def __init__(self, parent, image_path: Path):
        super().__init__(parent)
        self.title(f"Preview — {image_path.name}")
        self.geometry("1024x800")
        self.configure(bg=BG)
        self.path = image_path
        self.zoom = 1.0
        self.photo = None
        self.pil_img = None

        bar = tk.Frame(self, bg=PANEL, padx=10, pady=6)
        bar.pack(fill="x")
        tk.Label(bar, text=f"{image_path.name}  •  Scroll = Zoom  •  Drag = Pan", fg=MUTED, bg=PANEL, font=("Segoe UI", 9)).pack(side="left")
        tk.Button(bar, text="Reset 100%", command=self._reset, bg=PANEL_ALT, fg=TEXT, relief="flat", padx=8, pady=3).pack(side="right", padx=(4, 0))
        tk.Button(bar, text="Fit", command=self._fit, bg=PANEL_ALT, fg=TEXT, relief="flat", padx=8, pady=3).pack(side="right")

        self.canvas = tk.Canvas(self, bg="#090b0f", highlightthickness=0, cursor="fleur")
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<MouseWheel>", self._on_wheel)
        self.canvas.bind("<ButtonPress-1>", lambda e: self.canvas.scan_mark(e.x, e.y))
        self.canvas.bind("<B1-Motion>", lambda e: self.canvas.scan_dragto(e.x, e.y, gain=1))

        if HAS_PIL and image_path.exists():
            self.pil_img = Image.open(image_path).convert("RGBA")
            self.after(50, self._fit)

    def _fit(self):
        if not self.pil_img:
            return
        cw = max(100, self.canvas.winfo_width() - 20)
        ch = max(100, self.canvas.winfo_height() - 20)
        self.zoom = min(cw / self.pil_img.width, ch / self.pil_img.height, 1.0)
        self._render()

    def _reset(self):
        self.zoom = 1.0
        self._render()

    def _on_wheel(self, event):
        factor = 1.15 if event.delta > 0 else 0.87
        self.zoom = max(0.1, min(6.0, self.zoom * factor))
        self._render()

    def _render(self):
        if not self.pil_img:
            return
        nw = max(1, int(self.pil_img.width * self.zoom))
        nh = max(1, int(self.pil_img.height * self.zoom))
        resized = self.pil_img.resize((nw, nh), Image.LANCZOS)
        self.photo = ImageTk.PhotoImage(resized)
        self.canvas.delete("all")
        self.canvas.create_image(max(nw // 2, self.canvas.winfo_width() // 2), max(nh // 2, self.canvas.winfo_height() // 2), image=self.photo)
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))


class CompareWindow(tk.Toplevel):
    """Interactive Before (Reference) vs After (Generated) viewer with wipe slider & side-by-side mode."""

    def __init__(self, parent, ref_path: Path, out_path: Path):
        super().__init__(parent)
        self.title("Compare — Reference vs Generated")
        self.geometry("1024x740")
        self.configure(bg=BG)
        apply_dark_titlebar(self)

        self.ref_path = ref_path
        self.out_path = out_path
        self.mode = tk.StringVar(value="wipe")
        self.split_frac = 0.5
        self.photos = []
        self._ref_rgb = None
        self._out_rgb = None
        self._cur_size = (800, 600)

        bar = tk.Frame(self, bg=PANEL, padx=12, pady=7)
        bar.pack(fill="x")
        tk.Label(bar, text=f"BEFORE: {ref_path.name}   ⇄   AFTER: {out_path.name}", fg=TEXT, bg=PANEL, font=("Segoe UI", 9, "bold")).pack(side="left")
        tk.Button(bar, text="Side-by-Side", command=lambda: self._set_mode("side"), bg=PANEL_ALT, fg=TEXT, relief="flat", padx=8, pady=3, cursor="hand2").pack(side="right", padx=(4, 0))
        tk.Button(bar, text="Wipe Slider", command=lambda: self._set_mode("wipe"), bg=ACCENT, fg="#fff", relief="flat", padx=8, pady=3, cursor="hand2").pack(side="right")

        self.canvas = tk.Canvas(self, bg="#090b0f", highlightthickness=0, cursor="sb_h_double_arrow")
        self.canvas.pack(fill="both", expand=True, padx=10, pady=10)
        self.canvas.bind("<Configure>", lambda e: self._render())
        self.canvas.bind("<B1-Motion>", self._on_drag)
        self.canvas.bind("<Button-1>", self._on_drag)

        if HAS_PIL and ref_path.exists() and out_path.exists():
            self._ref_rgb = Image.open(ref_path).convert("RGB")
            self._out_rgb = Image.open(out_path).convert("RGB")
        self.after(60, self._render)

    def _set_mode(self, mode: str):
        self.mode.set(mode)
        self.canvas.configure(cursor="sb_h_double_arrow" if mode == "wipe" else "arrow")
        self._render()

    def _on_drag(self, event):
        if self.mode.get() != "wipe":
            return
        cw = max(1, self.canvas.winfo_width())
        self.split_frac = max(0.02, min(0.98, event.x / cw))
        self._render()

    def _render(self):
        if not HAS_PIL or not self._ref_rgb or not self._out_rgb:
            return
        cw = max(200, self.canvas.winfo_width())
        ch = max(200, self.canvas.winfo_height())
        self.canvas.delete("all")
        self.photos.clear()

        if self.mode.get() == "side":
            half = max(100, (cw - 16) // 2)
            for idx, im in enumerate((self._ref_rgb, self._out_rgb)):
                copy = im.copy()
                copy.thumbnail((half, ch - 20), Image.LANCZOS)
                ph = ImageTk.PhotoImage(copy)
                self.photos.append(ph)
                x = half // 2 if idx == 0 else half + 16 + half // 2
                self.canvas.create_image(x, ch // 2, image=ph)
                self.canvas.create_text(x, 16, text="BEFORE" if idx == 0 else "AFTER", fill=TEXT, font=("Segoe UI", 9, "bold"))
            return

        # Wipe slider mode
        scale = min((cw - 20) / self._out_rgb.width, (ch - 20) / self._out_rgb.height)
        tw = max(1, int(self._out_rgb.width * scale))
        th = max(1, int(self._out_rgb.height * scale))
        after_im = self._out_rgb.resize((tw, th), Image.LANCZOS)
        before_im = self._ref_rgb.resize((tw, th), Image.LANCZOS)

        x0 = (cw - tw) // 2
        y0 = (ch - th) // 2
        split_x_canvas = int(cw * self.split_frac)
        split_px = max(0, min(tw, split_x_canvas - x0))

        comp = after_im.copy()
        if split_px > 0:
            comp.paste(before_im.crop((0, 0, split_px, th)), (0, 0))
        ph = ImageTk.PhotoImage(comp)
        self.photos.append(ph)
        self.canvas.create_image(cw // 2, ch // 2, image=ph)
        line_x = x0 + split_px
        self.canvas.create_line(line_x, y0, line_x, y0 + th, fill="#ffffff", width=2)
        self.canvas.create_oval(line_x - 10, ch // 2 - 10, line_x + 10, ch // 2 + 10, fill=ACCENT, outline="#ffffff", width=2)
        self.canvas.create_text(x0 + 36, y0 + 18, text="BEFORE", fill="#fff", font=("Segoe UI", 8, "bold"))
        self.canvas.create_text(x0 + tw - 34, y0 + 18, text="AFTER", fill="#fff", font=("Segoe UI", 8, "bold"))


def apply_dark_titlebar(win: tk.Misc):
    """Applies Windows 10/11 dark mode titlebar chrome (no-op elsewhere)."""
    if os.name != "nt":
        return
    try:
        import ctypes
        win.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(win.winfo_id()) or win.winfo_id()
        val = ctypes.c_int(1)
        # DWMWA_USE_IMMERSIVE_DARK_MODE = 20 (fallback 19 for older Win10)
        res = ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(val), ctypes.sizeof(val))
        if res != 0:
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 19, ctypes.byref(val), ctypes.sizeof(val))
    except Exception:
        pass


class GalleryGridWindow(tk.Toplevel):
    """Full-window scrollable thumbnail grid with search filter and actions."""

    def __init__(self, parent, output_dir: Path, on_use_ref, on_restore_prompt):
        super().__init__(parent)
        self.title("Gallery — Output Images")
        self.geometry("980x680")
        self.configure(bg=BG)
        apply_dark_titlebar(self)
        self.output_dir = output_dir
        self.on_use_ref = on_use_ref
        self.on_restore_prompt = on_restore_prompt
        self.photos = []
        self.search_var = tk.StringVar()

        top = tk.Frame(self, bg=PANEL, padx=12, pady=8)
        top.pack(fill="x")
        tk.Label(top, text="Gallery", fg=TEXT, bg=PANEL, font=("Segoe UI", 13, "bold")).pack(side="left")
        tk.Label(top, text="  Filter:", fg=MUTED, bg=PANEL, font=("Segoe UI", 9)).pack(side="left", padx=(12, 4))
        ent = tk.Entry(top, textvariable=self.search_var, width=28, bg=PANEL_ALT, fg=TEXT, insertbackground=TEXT, relief="flat")
        ent.pack(side="left")
        self.search_var.trace_add("write", lambda *_: self._refresh())
        tk.Button(top, text="Refresh", command=self._refresh, bg=PANEL_ALT, fg=TEXT, relief="flat", padx=10, pady=4, cursor="hand2").pack(side="right")

        wrap = tk.Frame(self, bg=BG)
        wrap.pack(fill="both", expand=True, padx=10, pady=10)
        self.canvas = tk.Canvas(wrap, bg=BG, highlightthickness=0)
        vsb = tk.Scrollbar(wrap, orient="vertical", command=self.canvas.yview)
        self.grid_frame = tk.Frame(self.canvas, bg=BG)
        self.grid_frame.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.create_window((0, 0), window=self.grid_frame, anchor="nw")
        self.canvas.configure(yscrollcommand=vsb.set)
        vsb.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self._refresh()

    def _refresh(self):
        for w in self.grid_frame.winfo_children():
            w.destroy()
        self.photos.clear()
        if not self.output_dir.exists():
            return
        q = self.search_var.get().strip().lower()
        exts = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
        files = sorted([p for p in self.output_dir.iterdir() if p.is_file() and p.suffix.lower() in exts and (not q or q in p.name.lower())], key=lambda p: p.stat().st_mtime, reverse=True)
        if not files:
            tk.Label(self.grid_frame, text="No matching images found.", fg=MUTED, bg=BG, font=("Segoe UI", 11)).grid(row=0, column=0, padx=20, pady=20)
            return
        cols = 4
        for idx, p in enumerate(files[:80]):
            r, c = divmod(idx, cols)
            card = tk.Frame(self.grid_frame, bg=PANEL, highlightbackground=BORDER, highlightthickness=1, padx=6, pady=6)
            card.grid(row=r, column=c, padx=6, pady=6, sticky="n")
            if HAS_PIL:
                try:
                    with Image.open(p) as im:
                        im.thumbnail((200, 200), Image.LANCZOS)
                        ph = ImageTk.PhotoImage(im.copy())
                    self.photos.append(ph)
                    tk.Button(card, image=ph, bg="#090b0f", relief="flat", command=lambda fp=p: ZoomImageWindow(self, fp), cursor="hand2").pack()
                except Exception:
                    continue
            tk.Label(card, text=p.name[:26], fg=MUTED, bg=PANEL, font=("Consolas", 7)).pack(pady=(3, 2))
            btns = tk.Frame(card, bg=PANEL)
            btns.pack(fill="x")
            tk.Button(btns, text="Ref", command=lambda fp=p: self.on_use_ref(str(fp)), bg=PANEL_ALT, fg=TEXT, relief="flat", font=("Segoe UI", 7), padx=5, pady=1, cursor="hand2").pack(side="left", padx=(0, 2))
            tk.Button(btns, text="Prompt", command=lambda fp=p: self.on_restore_prompt(fp), bg=PANEL_ALT, fg=TEXT, relief="flat", font=("Segoe UI", 7), padx=5, pady=1, cursor="hand2").pack(side="left", padx=(0, 2))
            tk.Button(btns, text="Del", command=lambda fp=p: (fp.unlink(missing_ok=True), self._refresh()) if messagebox.askyesno("Delete", f"Delete '{fp.name}'?") else None, bg="#b33644", fg=TEXT, relief="flat", font=("Segoe UI", 7), padx=5, pady=1, cursor="hand2").pack(side="right")


class MiniWebSocketClient:
    """
    Tiny zero-dependency RFC 6455 WebSocket client for ComfyUI /ws progress events.
    Calls on_event(msg_type, data_dict) for JSON messages.
    """

    def __init__(self, host: str, port: int, client_id: str, on_event):
        self.host = host
        self.port = port
        self.client_id = client_id
        self.on_event = on_event
        self.stop_event = threading.Event()
        self.sock: socket.socket | None = None

    def start(self):
        threading.Thread(target=self._run, daemon=True).start()

    def stop(self):
        self.stop_event.set()
        if self.sock:
            try:
                self.sock.close()
            except Exception:
                pass

    def _run(self):
        while not self.stop_event.is_set():
            try:
                self.sock = socket.create_connection((self.host, self.port), timeout=5.0)
                key = base64.b64encode(os.urandom(16)).decode("ascii")
                req = (
                    f"GET /ws?clientId={self.client_id} HTTP/1.1\r\n"
                    f"Host: {self.host}:{self.port}\r\n"
                    "Upgrade: websocket\r\n"
                    "Connection: Upgrade\r\n"
                    f"Sec-WebSocket-Key: {key}\r\n"
                    "Sec-WebSocket-Version: 13\r\n\r\n"
                )
                self.sock.sendall(req.encode("ascii"))
                buf = b""
                while b"\r\n\r\n" not in buf:
                    chunk = self.sock.recv(1024)
                    if not chunk:
                        raise ConnectionError("Handshake closed")
                    buf += chunk
                if b"101" not in buf.split(b"\r\n", 1)[0]:
                    raise ConnectionError("WebSocket upgrade rejected")
                self.sock.settimeout(2.0)
                leftover = buf.split(b"\r\n\r\n", 1)[1]
                self._read_frames(leftover)
            except Exception:
                if not self.stop_event.is_set():
                    time.sleep(2.0)
            finally:
                if self.sock:
                    try:
                        self.sock.close()
                    except Exception:
                        pass
                    self.sock = None

    def _recv_exact(self, n: int, cache: bytearray) -> bytes:
        while len(cache) < n:
            if self.stop_event.is_set():
                raise ConnectionError("Stopped")
            try:
                chunk = self.sock.recv(max(4096, n - len(cache)))
                if not chunk:
                    raise ConnectionError("Closed")
                cache.extend(chunk)
            except socket.timeout:
                continue
        out = bytes(cache[:n])
        del cache[:n]
        return out

    def _read_frames(self, initial: bytes):
        cache = bytearray(initial)
        while not self.stop_event.is_set():
            hdr = self._recv_exact(2, cache)
            opcode = hdr[0] & 0x0F
            masked = (hdr[1] & 0x80) != 0
            length = hdr[1] & 0x7F
            if length == 126:
                length = struct.unpack("!H", self._recv_exact(2, cache))[0]
            elif length == 127:
                length = struct.unpack("!Q", self._recv_exact(8, cache))[0]
            mask = self._recv_exact(4, cache) if masked else None
            payload = bytearray(self._recv_exact(length, cache))
            if mask:
                for i in range(length):
                    payload[i] ^= mask[i % 4]
            if opcode == 0x8:  # close
                return
            if opcode == 0x1:  # text JSON
                try:
                    msg = json.loads(payload.decode("utf-8", errors="replace"))
                    self.on_event(msg.get("type", ""), msg.get("data") or {})
                except Exception:
                    pass
