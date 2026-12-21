@echo off
title SteelSeries Sonar (Lite Go Host)
cd /d "%~dp0"

if not exist "%~dp0sonar_host.exe" (
    echo [!] sonar_host.exe not found. Run: cd host ^&^& go build -ldflags "-H windowsgui -s -w" -o ..\sonar_host.exe .
    pause
    exit /b 1
)

:: If host is already running, just open the original Sonar UI (no UAC needed)
powershell -NoProfile -Command "try { Invoke-RestMethod -Uri 'http://127.0.0.1:47319/api/status' -TimeoutSec 1 | Out-Null; exit 0 } catch { exit 1 }"
if %errorlevel%==0 (
    start "" "%~dp0sonar_host.exe"
    exit /b
)

:: Stop elevated GG processes if running
net session >nul 2>&1
if %errorlevel% neq 0 (
    echo [*] Requesting Administrator privileges to stop SteelSeries GG if needed...
    powershell -NoProfile -Command "Start-Process cmd.exe -ArgumentList '/c \"\"%~f0\"\"' -Verb RunAs"
    exit /b
)

start "" "%~dp0sonar_host.exe" -kill-gg -log "%~dp0sonar_host.log"
