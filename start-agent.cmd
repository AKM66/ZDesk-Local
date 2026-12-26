@echo off
setlocal
cd /d "%~dp0"
rem Dedicated LOCAL service; never re-use the regular CUDA server.
set "OLLAMA_HOST=127.0.0.1:11435"
set "OLLAMA_MODELS=%CD%\models"
set "CUDA_VISIBLE_DEVICES=-1"
set "OLLAMA_VULKAN=1"
set "OLLAMA_NO_CLOUD=1"
set "OLLAMA_KEEP_ALIVE=10m"
set "OLLAMA_MAX_LOADED_MODELS=1"
set "OLLAMA_NUM_PARALLEL=1"
if not exist "ollama\ollama.exe" goto missing
curl.exe --noproxy "*" -fsS http://127.0.0.1:11435/api/tags >nul 2>nul && goto model
start "ZDesk local Ollama" /min "ollama\ollama.exe" serve
curl.exe --noproxy "*" -fsS --retry 20 --retry-connrefused --retry-delay 1 http://127.0.0.1:11435/api/tags >nul || goto fail
:model
curl.exe --noproxy "*" -fsS http://127.0.0.1:11435/api/tags | findstr /L /C:"qwen2.5vl:3b" >nul || goto missingmodel
if exist "agent.py" (
 python -B -c "import tkinter; from PIL import ImageGrab" || goto pythonfail
 python -B agent.py
) else if exist "ZDesk.exe" (
 start "" ZDesk.exe
) else goto fail
exit /b
:missing
echo Local Ollama runtime missing. Install it deliberately before offline use.
pause
exit /b 1
:missingmodel
echo Local qwen2.5vl:3b model missing. Download it deliberately before offline use. No automatic cloud requests.
pause
exit /b 1
:pythonfail
echo Python Tk/Pillow missing. Install the local dependencies before launching.
pause
exit /b 1
:fail
echo Local ZDesk startup failed. Check localhost port 11435 and model files.
pause
exit /b 1
