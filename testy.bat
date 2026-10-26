@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Testy
rem Testy automatyczne (dopasowanie ofert, ceny, komputery, kolejka, czytanie stron) - bez internetu
call _srodowisko.bat || goto :error
".venv\Scripts\python.exe" -m unittest discover -s testy -t . -v
pause
exit /b

:error
echo Cos poszlo nie tak. Czy Python jest zainstalowany?
pause
