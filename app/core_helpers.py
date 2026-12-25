"""Helpers the web server needs. No window toolkit here, so the server starts without one."""
import base64
import json
import os
import socket
import struct
import threading
import time
from pathlib import Path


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
