@echo off
setlocal enabledelayedexpansion
title Lumira Studio — First-Time Portable Setup

set "ROOT=%~dp0"
if "%ROOT:~-1%"=="\" set "ROOT=%ROOT:~0,-1%"

echo ================================================================
echo   Lumira Studio — First-Time Portable Engine Installer
echo ================================================================
echo.
echo   This installs a self-contained Python + ComfyUI + PyTorch CUDA
echo   environment strictly inside:
echo     %ROOT%\engine\
echo.
echo   Requirements:
echo     - Windows 10 or 11 (64-bit)
echo     - NVIDIA GPU with up-to-date driver
echo     - ~8 GB free for engine (+ ~22 GB for recommended models)
echo     - Internet connection (first time only)
echo.

if exist "%ROOT%\engine\ComfyUI\.venv\Scripts\python.exe" (
    echo [INFO] Engine is already installed in %ROOT%\engine\
    echo        Launching Lumira...
    call "%ROOT%\Start.bat"
    exit /b 0
)

where git >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Git is required to clone ComfyUI.
    echo         Download it from https://git-scm.com/download/win and re-run Install.bat.
    pause
    exit /b 1
)

if not exist "%ROOT%\engine" mkdir "%ROOT%\engine"
if not exist "%ROOT%\models\diffusion_models" mkdir "%ROOT%\models\diffusion_models"
if not exist "%ROOT%\models\text_encoders" mkdir "%ROOT%\models\text_encoders"
if not exist "%ROOT%\models\vae" mkdir "%ROOT%\models\vae"
if not exist "%ROOT%\models\loras" mkdir "%ROOT%\models\loras"
if not exist "%ROOT%\models\upscale_models" mkdir "%ROOT%\models\upscale_models"
if not exist "%ROOT%\models\captioners" mkdir "%ROOT%\models\captioners"
if not exist "%ROOT%\library\characters" mkdir "%ROOT%\library\characters"
if not exist "%ROOT%\library\clothing" mkdir "%ROOT%\library\clothing"
if not exist "%ROOT%\library\items" mkdir "%ROOT%\library\items"
if not exist "%ROOT%\library\environments" mkdir "%ROOT%\library\environments"
if not exist "%ROOT%\input" mkdir "%ROOT%\input"
if not exist "%ROOT%\output" mkdir "%ROOT%\output"
if not exist "%ROOT%\logs" mkdir "%ROOT%\logs"
if not exist "%ROOT%\cache" mkdir "%ROOT%\cache"

echo [1/4] Downloading portable Python 3.13 (python-build-standalone)...
set "PY_URL=https://github.com/astral-sh/python-build-standalone/releases/download/20260211/cpython-3.13.12+20260211-x86_64-pc-windows-msvc-install_only.tar.gz"
curl.exe -L --retry 5 -o "%ROOT%\engine\python.tar.gz" "%PY_URL%"
if errorlevel 1 (
    echo [ERROR] Failed to download portable Python.
    pause
    exit /b 1
)
mkdir "%ROOT%\engine\python" >nul 2>&1
tar -xzf "%ROOT%\engine\python.tar.gz" -C "%ROOT%\engine\python" --strip-components=1
del "%ROOT%\engine\python.tar.gz" >nul 2>&1

echo [2/4] Cloning ComfyUI into engine\ComfyUI...
git clone --depth 1 https://github.com/comfyanonymous/ComfyUI.git "%ROOT%\engine\ComfyUI"
if errorlevel 1 (
    echo [ERROR] Failed to clone ComfyUI.
    pause
    exit /b 1
)

echo [3/4] Creating portable virtual environment & installing PyTorch CUDA + packages...
"%ROOT%\engine\python\python.exe" -m venv "%ROOT%\engine\ComfyUI\.venv"
set "VPY=%ROOT%\engine\ComfyUI\.venv\Scripts\python.exe"
"%VPY%" -m pip install --upgrade pip
"%VPY%" -m pip install torch torchvision torchaudio --index-url https://download.pytorch.org/whl/cu128
"%VPY%" -m pip install -r "%ROOT%\engine\ComfyUI\requirements.txt"
"%VPY%" -m pip install accelerate bitsandbytes
"%ROOT%\engine\python\python.exe" -m pip install tkinterdnd2 pillow

echo [4/4] Setup complete!
echo.
echo   Everything is installed inside: %ROOT%\
echo   Next: Start.bat will launch Lumira — click the glowing "Setup" button
echo   to auto-detect your GPU and download the recommended models.
echo.
call "%ROOT%\Start.bat"
exit /b 0
