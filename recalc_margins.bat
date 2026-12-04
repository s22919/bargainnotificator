@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Przeliczanie marzy
rem After editing cena_max / szacowana_cena by hand - recalculates the marza column in both folders
call _setup_env.bat || goto :error
".venv\Scripts\python.exe" update_prices.py --margin --folder categories
".venv\Scripts\python.exe" update_prices.py --margin --folder categories_test
pause
exit /b

:error
echo Cos poszlo nie tak. Czy Python jest zainstalowany?
pause
