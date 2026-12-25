"""
Starts a Python script and stops it as soon as Lumira goes away.
Lumira holds the other end of stdin; when that closes for any reason, even a crash or a
killed launcher, this process ends too. That works the same on Windows, Linux and macOS.
Usage: comfy_runner.py <folder> <script> [args...]
"""
import os
import runpy
import sys
import threading


def _watch_parent():
    try:
        while sys.stdin.buffer.raw.read(1024):
            pass
    finally:
        os._exit(0)


if __name__ == "__main__":
    folder, script = os.path.abspath(sys.argv[1]), sys.argv[2]
    threading.Thread(target=_watch_parent, daemon=True).start()
    os.chdir(folder)
    sys.path[0] = folder
    sys.argv = [os.path.join(folder, script)] + sys.argv[3:]
    runpy.run_path(sys.argv[0], run_name="__main__")
