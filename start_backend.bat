@echo off
title Digital 3D Heart - Backend API
echo ============================================================
echo Starting Digital 3D Heart Backend (FastAPI on Port 8000)...
echo ============================================================
cd /d "%~dp0"
python -m uvicorn backend.app:app --host 127.0.0.1 --port 8000
pause
