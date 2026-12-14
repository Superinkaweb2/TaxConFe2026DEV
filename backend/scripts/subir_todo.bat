@echo off
setlocal

rem Sube master a los dos remotes del proyecto.
rem origin = cuenta del desarrollador (conectado a Vercel)
rem empresa = repositorio del gerente (copia, rama main)

cd /d "%~dp0\..\.."

echo.
echo ============================================================
echo 1/2) git push origin master
echo ============================================================
git push origin master
echo.
echo Resultado origin (codigo de salida): %ERRORLEVEL%
echo.

echo ============================================================
echo 2/2) git push empresa master:main
echo ============================================================
git push empresa master:main
echo.
echo Resultado empresa (codigo de salida): %ERRORLEVEL%
echo.

pause
endlocal
