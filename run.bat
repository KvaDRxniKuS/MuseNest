@echo off
chcp 65001 >nul 2>&1
cd /d "%~dp0"

where pythonw >nul 2>nul
if errorlevel 1 goto console

rem Background mode: no console window, the app lives in the system tray.
start "MuseNest" /b pythonw start.py
echo [OK] MuseNest запущен в фоновом режиме - иконка в трее (зелёный значок).
echo      Клик по иконке открывает диспетчер, "Выход" останавливает приложение.
timeout /t 2 >nul
exit /b 0

:console
where python >nul 2>nul
if errorlevel 1 (
    echo [!] Python not found. Install from python.org
    pause
    exit /b 1
)

python start.py
echo.
pause
exit /b %ERRORLEVEL%
