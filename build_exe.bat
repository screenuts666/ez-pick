@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo Creazione virtual environment .venv...
    py -m venv .venv
)
echo Installazione PyInstaller in .venv...
.venv\Scripts\pip install --quiet --upgrade pyinstaller
echo Compilazione dist\ez-pick.exe...
.venv\Scripts\pyinstaller --noconfirm --onefile --windowed --name "ez-pick" ez_pick.py
echo.
echo Fatto! Eseguibile pronto in: %~dp0dist\ez-pick.exe
pause
