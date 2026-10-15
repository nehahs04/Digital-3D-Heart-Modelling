@echo off
title Launch Digital 3D Heart Platform
echo Starting Digital 3D Heart System...
start "Backend" cmd /c "%~dp0start_backend.bat"
timeout /t 3 /nobreak >nul
start "Frontend" cmd /c "%~dp0start_frontend.bat"
echo Started Backend (http://127.0.0.1:8000) and Frontend (http://localhost:5173).
echo You can also start the public tunnel anytime using start_tunnel.bat.
pause
