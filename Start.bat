@echo off
setlocal enabledelayedexpansion
set "ROOT=%~dp0"
if "%ROOT:~-1%"=="\" set "ROOT=%ROOT:~0,-1%"

REM Zero-trace portable caches (never pollute %USERPROFILE%\.cache on another PC)
if not exist "%ROOT%\cache\hf" mkdir "%ROOT%\cache\hf" >nul 2>&1
if not exist "%ROOT%\cache\torch" mkdir "%ROOT%\cache\torch" >nul 2>&1
if not exist "%ROOT%\cache\pip" mkdir "%ROOT%\cache\pip" >nul 2>&1
if not exist "%ROOT%\cache\xdg" mkdir "%ROOT%\cache\xdg" >nul 2>&1
set "HF_HOME=%ROOT%\cache\hf"
set "HUGGINGFACE_HUB_CACHE=%ROOT%\cache\hf\hub"
set "TRANSFORMERS_CACHE=%ROOT%\cache\hf\transformers"
set "TORCH_HOME=%ROOT%\cache\torch"
set "PIP_CACHE_DIR=%ROOT%\cache\pip"
set "XDG_CACHE_HOME=%ROOT%\cache\xdg"

REM Make the bundled venv 100%% portable across ANY drive letter / folder / spaces
if exist "%ROOT%\engine\ComfyUI\.venv\pyvenv.cfg" (
    > "%ROOT%\engine\ComfyUI\.venv\pyvenv.cfg" (
        echo home = %ROOT%\engine\python
        echo implementation = CPython
        echo uv = 0.13.4
        echo version_info = 3.13.12
        echo include-system-site-packages = false
    )
)

start "" "%ROOT%\engine\python\pythonw.exe" "%ROOT%\app\web_server.py"
