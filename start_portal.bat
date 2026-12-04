@echo off
cd /d "%~dp0"
echo Starting Disc Preservation & Ripping Portal at http://127.0.0.1:8765
".venv\Scripts\uvicorn.exe" disc_portal.app:app --host 127.0.0.1 --port 8765
pause
