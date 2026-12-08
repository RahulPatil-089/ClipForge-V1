@echo off
setlocal
cd /d "%~dp0"
set "HF_HOME=E:\AI-Models\HuggingFace"
set "HF_HUB_CACHE=%HF_HOME%\hub"
set "PIP_CACHE_DIR=E:\Cache\pip"
set "npm_config_cache=E:\Cache\npm"
set "TEMP=%~dp0data\temp"
set "TMP=%TEMP%"
set "TMPDIR=%TEMP%"
set "PYTHONDONTWRITEBYTECODE=1"
set "PYTHONUTF8=1"
if not exist ".venv\Scripts\python.exe" (
  echo ClipForge requires its virtual environment. See README.md.
  pause
  exit /b 1
)
echo ClipForge runs at http://127.0.0.1:8765
".venv\Scripts\python.exe" -B app.py
if errorlevel 1 pause
