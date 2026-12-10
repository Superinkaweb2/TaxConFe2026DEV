@echo off
cd /d "%~dp0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0scripts\demo_iniciar.ps1" -Publico
exit /b %errorlevel%
