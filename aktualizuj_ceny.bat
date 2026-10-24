@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Aktualizacja cen (ogloszenia)
rem Mediana cen z obecnych ogloszen OLX i Allegro Lokalnie -> folder kategorie
rem Tylko jedna kategoria: aktualizuj_ceny.bat --kategoria gpu
call _srodowisko.bat || goto :error
".venv\Scripts\python.exe" aktualizuj_ceny.py %*
pause
exit /b

:error
echo Cos poszlo nie tak. Czy Python jest zainstalowany?
pause
