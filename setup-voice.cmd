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
py -3.12 -B setup_voice.py
if errorlevel 1 echo Optional neural voice setup did not complete. Windows local voice still works.
pause
