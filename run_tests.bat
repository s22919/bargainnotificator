@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Testy
rem Automated tests (offer matching, prices, PCs, queue, page parsing) - no internet needed
call _setup_env.bat || goto :error
".venv\Scripts\python.exe" -m unittest discover -s tests -t . -v
pause
exit /b

:error
echo Cos poszlo nie tak. Czy Python jest zainstalowany?
pause
