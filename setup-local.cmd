@echo off
setlocal EnableExtensions DisableDelayedExpansion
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
set "OLLAMA_HOST=127.0.0.1:11435"
set "OLLAMA_MODELS=%CD%\models"
set "CUDA_VISIBLE_DEVICES=-1"
set "OLLAMA_VULKAN=1"
set "OLLAMA_NO_CLOUD=1"
set "OLLAMA_KEEP_ALIVE=20m"
set "OLLAMA_MAX_LOADED_MODELS=1"
set "OLLAMA_NUM_PARALLEL=1"
echo ZDesk one-time local setup - Windows x64
echo Runtime: Ollama v0.40.26; model: qwen3.5:4b-q4_K_M.
echo Fresh setup downloads about 5 GB from official sources and needs extra disk space.
echo After setup, inference and screen recognition use only this computer.
curl.exe --noproxy "*" -fsS --max-time 3 http://127.0.0.1:11435/api/tags >nul 2>nul
if not errorlevel 1 (
    powershell.exe -NoLogo -NoProfile -NonInteractive -File "%CD%\runtime-owner.ps1" -Mode Listener || goto conflict
    powershell.exe -NoLogo -NoProfile -NonInteractive -File "%CD%\runtime-owner.ps1" -Mode Ready && goto ready
)
choice /C YN /N /M "Proceed with setup and required downloads? [Y/N] "
if errorlevel 2 exit /b 0
if errorlevel 1 goto install
exit /b 1
:install
if exist "ollama\ollama.exe" goto model
if exist "ollama" (
    echo An incomplete ollama directory exists. Move it aside manually and retry.
    goto fail
)
if exist "ollama-staging" (
    echo An incomplete ollama-staging directory exists. Move it aside manually and retry.
    goto fail
)
if not exist "ollama-windows-amd64.zip" (
    echo Downloading official Ollama Windows x64 archive...
    curl.exe -fL --retry 3 --output "ollama-windows-amd64.zip.part" "https://github.com/ollama/ollama/releases/download/v0.40.26/ollama-windows-amd64.zip" || goto fail
    move /Y "ollama-windows-amd64.zip.part" "ollama-windows-amd64.zip" >nul || goto fail
)
echo Verifying published SHA-256...
powershell.exe -NoLogo -NoProfile -NonInteractive -Command "if ((Get-FileHash -LiteralPath 'ollama-windows-amd64.zip' -Algorithm SHA256).Hash.ToLowerInvariant() -ne '29af00634c3e9122d0c48bc4973b96b5a1fd62ce359b0a25043c36c522bfc891') { exit 1 }" || goto badhash
mkdir "ollama-staging" || goto fail
tar.exe -xf "ollama-windows-amd64.zip" -C "ollama-staging" || goto fail
if not exist "ollama-staging\ollama.exe" goto fail
ren "ollama-staging" "ollama" || goto fail
:model
curl.exe --noproxy "*" -fsS http://127.0.0.1:11435/api/tags >nul 2>nul && goto existing
setlocal
if not exist "%CD%\.zdesk-state\ollama-home" mkdir "%CD%\.zdesk-state\ollama-home"
set "HOME=%CD%\.zdesk-state\ollama-home"
set "USERPROFILE=%HOME%"
set "LOCALAPPDATA=%HOME%\AppData\Local"
set "APPDATA=%HOME%\AppData\Roaming"
start "ZDesk local Ollama" /min "ollama\ollama.exe" serve
endlocal
curl.exe --noproxy "*" -fsS --retry 20 --retry-connrefused --retry-delay 1 http://127.0.0.1:11435/api/tags >nul || goto fail
powershell.exe -NoLogo -NoProfile -NonInteractive -File "%CD%\runtime-owner.ps1" -Mode Listener || goto conflict
:pull
powershell.exe -NoLogo -NoProfile -NonInteractive -File "%CD%\runtime-owner.ps1" -Mode Ready && goto ready
echo Downloading the local model; this can take a while...
setlocal
set "HOME=%CD%\.zdesk-state\ollama-home"
set "USERPROFILE=%HOME%"
set "LOCALAPPDATA=%HOME%\AppData\Local"
set "APPDATA=%HOME%\AppData\Roaming"
"ollama\ollama.exe" pull qwen3.5:4b-q4_K_M
set "PULL_RESULT=%ERRORLEVEL%"
endlocal & if not "%PULL_RESULT%"=="0" goto fail
powershell.exe -NoLogo -NoProfile -NonInteractive -File "%CD%\runtime-owner.ps1" -Mode Ready || goto fail
goto ready
:existing
powershell.exe -NoLogo -NoProfile -NonInteractive -File "%CD%\runtime-owner.ps1" -Mode Listener || goto conflict
goto pull
:conflict
echo Port 11435 belongs to another installation or cannot be verified.
echo ZDesk did not borrow or stop that service. Use an independent Windows environment for initial setup.
goto fail
:badhash
echo Archive checksum mismatch. Do not use this archive. Obtain a verified archive and retry.
goto fail
:ready
powershell.exe -NoLogo -NoProfile -NonInteractive -File "%CD%\runtime-owner.ps1" -Mode Ready || goto fail
echo Setup complete. Double-click start-agent.cmd to use ZDesk.
pause
exit /b 0
:fail
echo Setup did not complete. Check internet access, free disk space, and the messages above.
pause
exit /b 1