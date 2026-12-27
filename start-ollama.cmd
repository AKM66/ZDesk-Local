@echo off
cd /d "%~dp0"
set "OLLAMA_HOST=127.0.0.1:11435"
set "OLLAMA_MODELS=%CD%\models"
set "CUDA_VISIBLE_DEVICES=-1"
set "OLLAMA_VULKAN=1"
set "OLLAMA_NO_CLOUD=1"
set "OLLAMA_KEEP_ALIVE=20m"
set "OLLAMA_MAX_LOADED_MODELS=1"
set "OLLAMA_NUM_PARALLEL=1"
curl.exe --noproxy "*" -fsS --max-time 3 http://127.0.0.1:11435/api/tags >nul 2>nul
if not errorlevel 1 (
    powershell.exe -NoLogo -NoProfile -NonInteractive -File "%CD%\runtime-owner.ps1" -Mode Listener || goto conflict
    echo Existing verified service was not stopped.
    pause
    exit /b 0
)
"ollama\ollama.exe" serve
pause
:conflict
echo Existing service could not be verified; it was not stopped or reused.
pause
exit /b 1
