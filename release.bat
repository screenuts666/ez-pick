@echo off
setlocal
cd /d "%~dp0"

echo [1/4] Verifica working tree pulito...
for /f "delims=" %%i in ('git status --porcelain') do (
    echo ERRORE: ci sono modifiche non committate! Fai commit prima di rilasciare.
    exit /b 1
)

echo [2/4] Esecuzione test automatici...
python -m unittest discover -s tests -v
if errorlevel 1 (
    echo ERRORE: test falliti, rilascio annullato!
    exit /b 1
)

set /p VER=<VERSION
echo [3/4] Creazione tag annotato v%VER%...
git tag -a "v%VER%" -m "Release v%VER%"

echo [4/4] Push main + tag v%VER% (GitHub Actions compilera e pubblichera ez-pick.exe)...
git push origin main --tags
echo.
echo Fatto! Segui la build automatica su GitHub Actions.
endlocal
