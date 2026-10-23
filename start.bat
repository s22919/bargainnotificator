@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Instanotificator

if not exist ".venv\Scripts\python.exe" (
    echo Tworzenie srodowiska Python...
    python -m venv .venv || goto :error
)
if not exist "config.ini" (
    copy "config.example.ini" "config.ini" >nul
    echo Utworzono config.ini - wpisz w nim swoj webhook i ID z Discorda, potem uruchom ponownie.
    notepad config.ini
    pause
    exit /b
)
".venv\Scripts\python.exe" -m pip install -q -r requirements.txt || goto :error
".venv\Scripts\python.exe" main.py
pause
exit /b

:error
echo Cos poszlo nie tak. Czy Python jest zainstalowany?
pause
