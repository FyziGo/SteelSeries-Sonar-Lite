@echo off
title Stop Sonar Standalone
cd /d "%~dp0"
powershell -NoProfile -Command "try { Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:47319/api/quit' -TimeoutSec 3 | Out-Null; Write-Host '[+] Standalone Sonar stopped cleanly.' -ForegroundColor Green } catch { Get-Process -Name 'SteelSeriesSonar' -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue; Write-Host '[*] Stopped leftover Sonar process (host was not running).' -ForegroundColor Yellow }"
timeout /t 2 >nul
