@echo off
title Restore Factory SteelSeries GG

net session >nul 2>&1
if %errorlevel% neq 0 (
    echo [*] Requesting Administrator privileges...
    powershell -NoProfile -Command "Start-Process cmd.exe -ArgumentList '/c \"\"%~f0\"\"' -Verb RunAs"
    exit /b
)

cd /d "%~dp0"

echo [*] Stopping SteelSeries processes...
powershell -NoProfile -Command "Get-Process -Name 'SteelSeriesGGClient','SteelSeriesGG','SteelSeriesGGEZ','SteelSeriesEngine','SteelSeriesPrism','SteelSeriesSonar','SteelSeriesCaptureSvc' -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue; Start-Sleep -Seconds 2"

echo [*] Restoring ggez.db, app.asar, auto-update service, and removing firewall block rules...
python "%~dp0trim_gg.py" --restore
if %errorlevel% neq 0 (
    pause
    exit /b 1
)

echo [*] Starting stock SteelSeries GG...
powershell -NoProfile -Command "Start-Process -FilePath 'C:\Program Files\SteelSeries\GG\SteelSeriesGGEZ.exe' -ArgumentList '-dataPath=\"C:\ProgramData\SteelSeries\GG\" -dbEnv=production' -WorkingDirectory 'C:\Program Files\SteelSeries\GG'"
echo [+] Factory GG restored!
pause
