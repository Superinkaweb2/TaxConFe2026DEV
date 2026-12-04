@echo off
cd /d "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\demo_reiniciar_datos.ps1"
exit /b %errorlevel%
