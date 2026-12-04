@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Aktualizacja cen (ogloszenia)
rem Median of current OLX and Allegro Lokalnie listing prices -> categories folder
rem One category only: update_prices.bat --category gpu
call _setup_env.bat || goto :error
".venv\Scripts\python.exe" update_prices.py %*
pause
exit /b

:error
echo Cos poszlo nie tak. Czy Python jest zainstalowany?
pause
