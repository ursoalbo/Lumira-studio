"""
Starts a Python script and stops it as soon as Lumira goes away.
Lumira holds the other end of stdin; when that closes for any reason, even a crash or a
killed launcher, this process ends too. That works the same on Windows, Linux and macOS.
Usage: comfy_runner.py <folder> <script> [args...]
"""
import os
import runpy
import sys

import platform_support as plat


if __name__ == "__main__":
    folder, script = os.path.abspath(sys.argv[1]), sys.argv[2]
    plat.when_parent_exits(lambda: os._exit(0))
    os.chdir(folder)
    sys.path[0] = folder
    sys.argv = [os.path.join(folder, script)] + sys.argv[3:]
    runpy.run_path(sys.argv[0], run_name="__main__")
