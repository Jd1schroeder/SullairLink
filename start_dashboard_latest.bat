@echo off
setlocal

rem Run the dashboard from this checkout on a separate port so an older
rem SullairLink process on port 8765 cannot mask the current build.
set "ROOT=%~dp0"
set "PYTHON=%ROOT%.venv\Scripts\python.exe"
set "PYTHONPATH=%ROOT%src;%ROOT%"
set "SULLAIRLINK_WEB_PORT=8766"
set "URL=http://127.0.0.1:8766"

if not exist "%PYTHON%" (
    echo SullairLink virtual environment was not found:
    echo   %PYTHON%
    echo.
    pause
    exit /b 1
)

cd /d "%ROOT%"
echo Starting this checkout at %URL% ...
start "SullairLink Dashboard - latest build" "%PYTHON%" -m sullairlink
timeout /t 2 /nobreak >nul
start "" "%URL%"

endlocal
