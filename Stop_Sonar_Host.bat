@echo off
title Stop Sonar Lite Go Host
cd /d "%~dp0"
powershell -NoProfile -Command "try { Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:47319/api/quit' -TimeoutSec 3 | Out-Null; Write-Host '[+] Sonar Lite Go Host stopped cleanly.' -ForegroundColor Green } catch { Get-Process -Name 'sonar_host','SteelSeriesSonar' -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue; Write-Host '[*] Stopped leftover Sonar host processes.' -ForegroundColor Yellow }"
timeout /t 2 >nul
