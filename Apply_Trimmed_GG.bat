@echo off
title Apply Trimmed SteelSeries GG (Sonar Only)

:: Require Administrator so elevated SteelSeriesGGEZ.exe can be restarted cleanly
net session >nul 2>&1
if %errorlevel% neq 0 (
    echo [*] Requesting Administrator privileges...
    powershell -NoProfile -Command "Start-Process cmd.exe -ArgumentList '/c \"\"%~f0\"\"' -Verb RunAs"
    exit /b
)

cd /d "%~dp0"

echo [*] Stopping SteelSeries processes...
powershell -NoProfile -Command "Get-Process -Name 'SteelSeriesGGClient','SteelSeriesGG','SteelSeriesGGEZ','SteelSeriesEngine','SteelSeriesPrism','SteelSeriesSonar','SteelSeriesCaptureSvc' -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue; Start-Sleep -Seconds 2"

:: Auto-update blocking is ON by default; add --keep-updates below to allow updates.
echo [*] Applying safe trim (fullscreen Sonar, no sidebar, no Engine/Prism, firewall offline, no auto-update)...
python "%~dp0trim_gg.py" --apply --disable-engine --block-network
if %errorlevel% neq 0 (
    echo [!] Trim failed.
    pause
    exit /b 1
)

echo [*] Starting trimmed SteelSeries GG...
powershell -NoProfile -Command "Start-Process -FilePath 'C:\Program Files\SteelSeries\GG\SteelSeriesGGEZ.exe' -ArgumentList '-dataPath=\"C:\ProgramData\SteelSeries\GG\" -dbEnv=production' -WorkingDirectory 'C:\Program Files\SteelSeries\GG'"
echo [+] Done!
pause
