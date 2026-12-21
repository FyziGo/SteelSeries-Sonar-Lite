@echo off
title SteelSeries Sonar Standalone
cd /d "%~dp0"

where pythonw >nul 2>&1
if %errorlevel%==0 (
    start "" pythonw "%~dp0sonar_standalone.py" --kill-gg
) else (
    start "Sonar Standalone Host" python "%~dp0sonar_standalone.py" --kill-gg
)
