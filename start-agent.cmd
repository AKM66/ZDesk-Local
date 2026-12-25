@echo off
setlocal
cd /d "%~dp0"
set "OLLAMA_HOST=127.0.0.1:11434"
set "OLLAMA_MODELS=%CD%\models"
curl.exe -fsS http://127.0.0.1:11434/api/tags >nul 2>nul && goto model
if exist "ollama\ollama.exe" goto serve
echo Downloading Ollama for Windows x64...
curl.exe -fL --retry 3 -o ollama-download.zip https://github.com/ollama/ollama/releases/download/v0.40.26/ollama-windows-amd64.zip || goto fail
powershell -NoProfile -Command "if ((Get-FileHash 'ollama-download.zip').Hash -ne '29af00634c3e9122d0c48bc4973b96b5a1fd62ce359b0a25043c36c522bfc891') {exit 1}" || goto fail
if not exist ollama mkdir ollama
tar.exe -xf ollama-download.zip -C ollama || goto fail
:serve
start "ZDesk Ollama" /min "ollama\ollama.exe" serve
curl.exe -fsS --retry 15 --retry-connrefused --retry-delay 1 http://127.0.0.1:11434/api/tags >nul || goto fail
:model
echo Checking local vision model...
curl.exe -fsS http://127.0.0.1:11434/api/tags | findstr /L /C:"qwen2.5vl:3b" >nul && goto launch
echo Downloading vision model (3.2 GB)...
curl.exe -fS http://127.0.0.1:11434/api/pull -H "Content-Type: application/json" -d "{\"model\":\"qwen2.5vl:3b\",\"stream\":false}" || goto fail
:launch
if exist ZDesk.exe (
 start "" ZDesk.exe
) else (
 python agent.py
)
exit /b
:fail
echo Startup failed. Check network and disk space, then retry.
pause
exit /b 1
