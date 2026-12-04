@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Aktualizacja cen (wzor, folder testowy)
rem Shop price minus depreciation (depreciation.ini) -> categories_test folder
call _setup_env.bat || goto :error
".venv\Scripts\python.exe" update_prices.py --test %*
pause
exit /b

:error
echo Cos poszlo nie tak. Czy Python jest zainstalowany?
pause
