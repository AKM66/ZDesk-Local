@echo off
setlocal
cd /d "%~dp0"
powershell.exe -NoLogo -NoProfile -NonInteractive -File "%CD%\runtime-path-guard.ps1"
if errorlevel 1 (
 echo ZDesk refused this path to avoid unapproved C drive writes.
 pause
 exit /b 1
)
if not exist "%CD%\.zdesk-state\tmp" mkdir "%CD%\.zdesk-state\tmp"
if not exist "%CD%\.zdesk-state\tmp" exit /b 1
set "TEMP=%CD%\.zdesk-state\tmp"
set "TMP=%TEMP%"
set "TMPDIR=%TEMP%"
set "OLLAMA_TMPDIR=%TEMP%"
set "PIP_CACHE_DIR=%CD%\.zdesk-state\pip-cache"
rem Dedicated LOCAL service; never re-use the regular CUDA server.
set "OLLAMA_HOST=127.0.0.1:11435"
set "OLLAMA_MODELS=%CD%\models"
set "CUDA_VISIBLE_DEVICES=-1"
set "OLLAMA_VULKAN=1"
set "OLLAMA_NO_CLOUD=1"
set "OLLAMA_KEEP_ALIVE=20m"
set "OLLAMA_MAX_LOADED_MODELS=1"
set "OLLAMA_NUM_PARALLEL=1"
if not exist "ollama\ollama.exe" goto missing
curl.exe --noproxy "*" -fsS http://127.0.0.1:11435/api/tags >nul 2>nul && goto model
setlocal
if not exist "%CD%\.zdesk-state\ollama-home" mkdir "%CD%\.zdesk-state\ollama-home"
set "HOME=%CD%\.zdesk-state\ollama-home"
set "USERPROFILE=%HOME%"
set "LOCALAPPDATA=%HOME%\AppData\Local"
set "APPDATA=%HOME%\AppData\Roaming"
start "ZDesk local Ollama" /min "ollama\ollama.exe" serve
endlocal
curl.exe --noproxy "*" -fsS --retry 20 --retry-connrefused --retry-delay 1 http://127.0.0.1:11435/api/tags >nul || goto fail
:model
powershell.exe -NoLogo -NoProfile -NonInteractive -File "%CD%\runtime-owner.ps1" -Mode Listener || goto conflict
curl.exe --noproxy "*" -fsS http://127.0.0.1:11435/api/tags | findstr /L /C:"qwen3.5:4b-q4_K_M" >nul || goto missingmodel
powershell.exe -NoLogo -NoProfile -NonInteractive -File "%CD%\runtime-owner.ps1" -Mode Ready || goto missingmodel
if exist "ZDesk.exe" (
 start "" ZDesk.exe
) else if exist "agent.py" (
 python -B -c "import tkinter, numpy; from PIL import ImageGrab" || goto pythonfail
 python -B -c "import pathlib,subprocess,sys; p=pathlib.Path(sys.executable).with_name('pythonw.exe'); subprocess.Popen([str(p if p.is_file() else pathlib.Path(sys.executable)),'-B','agent.py'],creationflags=subprocess.CREATE_NO_WINDOW)" || goto fail
) else goto fail
exit /b
:conflict
echo Cannot verify this installation owns the local service. It was not stopped or reused.
pause
exit /b 1
:missing
echo Local Ollama runtime missing. Run setup-local.cmd once before offline use.
pause
exit /b 1
:missingmodel
echo Local qwen3.5:4b-q4_K_M model missing. Run setup-local.cmd once. No automatic cloud requests.
pause
exit /b 1
:pythonfail
echo Python Tk/Pillow/numpy missing. Install the local dependencies before launching.
pause
exit /b 1
:fail
echo Local ZDesk startup failed. Check localhost port 11435 and model files.
pause
exit /b 1
