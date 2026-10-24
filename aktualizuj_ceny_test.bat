@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Aktualizacja cen (wzor, folder testowy)
rem Cena nowego z morele.net minus utrata wartosci (wzory_test.ini) -> folder kategorie_test
call _srodowisko.bat || goto :error
".venv\Scripts\python.exe" aktualizuj_ceny.py --test %*
pause
exit /b

:error
echo Cos poszlo nie tak. Czy Python jest zainstalowany?
pause
