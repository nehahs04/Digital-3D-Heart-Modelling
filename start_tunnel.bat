@echo off
title Digital 3D Heart - Public Cloudflare HTTPS Tunnel
echo ============================================================
echo Starting Cloudflare Tunnel for Port 8000...
echo ============================================================
"C:\Users\91997\.gemini\antigravity\scratch\cloudflared.exe" tunnel --url http://127.0.0.1:8000
pause
