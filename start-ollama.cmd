@echo off
cd /d "%~dp0"
set "OLLAMA_MODELS=%CD%\models"
set "OLLAMA_HOST=127.0.0.1:11434"
"ollama\ollama.exe" serve
pause