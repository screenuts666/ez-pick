@echo off
setlocal
cd /d "%~dp0"
set /p VER=<VERSION
echo === Rilascio ez-pick v%VER% ===
call build_exe.bat
git tag -a "v%VER%" -m "Release v%VER%"
git push origin main --tags
gh release create "v%VER%" "dist\ez-pick.exe" --title "ez-pick v%VER%" --notes-file CHANGELOG.md
echo Fatto! Release v%VER% pubblicata su GitHub.
endlocal
