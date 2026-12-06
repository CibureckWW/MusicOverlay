@echo off
rem Запуск MusicOverlay из исходников (без консольного окна).
cd /d "%~dp0"

if exist "%~dp0.venv\Scripts\pythonw.exe" (
    start "" "%~dp0.venv\Scripts\pythonw.exe" "%~dp0MusicOverlay.py" %*
    exit /b 0
)

where pythonw >nul 2>nul
if %errorlevel%==0 (
    start "" pythonw "%~dp0MusicOverlay.py" %*
    exit /b 0
)

echo Python не найден. Установите Python 3.10-3.12 и зависимости:
echo   python -m venv .venv
echo   .venv\Scripts\python -m pip install -r requirements.txt
pause
