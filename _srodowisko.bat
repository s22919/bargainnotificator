@echo off
rem Przygotowuje srodowisko Python (wywolywany przez pozostale pliki .bat)
if not exist ".venv\Scripts\python.exe" (
    echo Tworzenie srodowiska Python...
    python -m venv .venv || exit /b 1
)
".venv\Scripts\python.exe" -m pip install -q -r requirements.txt || exit /b 1
exit /b 0
