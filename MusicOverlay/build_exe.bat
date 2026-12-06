@echo off
rem Сборка одного exe: dist\MusicOverlay.exe
cd /d "%~dp0"

if not exist "%~dp0.venv\Scripts\python.exe" (
    echo Сначала создайте окружение:
    echo   python -m venv .venv
    echo   .venv\Scripts\python -m pip install -r requirements.txt
    pause
    exit /b 1
)

"%~dp0.venv\Scripts\python.exe" -m pip install --quiet pyinstaller
"%~dp0.venv\Scripts\python.exe" "%~dp0tools\make_icon.py"
"%~dp0.venv\Scripts\python.exe" -m PyInstaller --noconfirm --clean MusicOverlay.spec

if exist "%~dp0dist\MusicOverlay.exe" (
    copy /y "%~dp0dist\MusicOverlay.exe" "%~dp0MusicOverlay.exe" >nul
    echo.
    echo Готово: %~dp0MusicOverlay.exe
) else (
    echo Сборка не удалась, смотрите вывод выше.
)
pause
