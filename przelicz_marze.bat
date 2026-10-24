@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Przeliczanie marzy
rem Po recznej zmianie cena_max / szacowana_cena - przelicza kolumne marza w obu folderach
call _srodowisko.bat || goto :error
".venv\Scripts\python.exe" aktualizuj_ceny.py --marza --folder kategorie
".venv\Scripts\python.exe" aktualizuj_ceny.py --marza --folder kategorie_test
pause
exit /b

:error
echo Cos poszlo nie tak. Czy Python jest zainstalowany?
pause
