@echo off
setlocal
cd /d "%~dp0"
py -3.12 -B setup_voice.py
if errorlevel 1 echo Optional neural voice setup did not complete. Windows local voice still works.
pause
