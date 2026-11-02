@echo off
setlocal

rem Start SullairLink from this repository regardless of the current folder.
set "ROOT=%~dp0"
set "PYTHON=%ROOT%.venv\Scripts\python.exe"
set "PYTHONPATH=%ROOT%src;%ROOT%"
set "URL=http://127.0.0.1:8765"

if not exist "%PYTHON%" (
    echo SullairLink virtual environment was not found:
    echo   %PYTHON%
    echo.
    echo Create the environment and install the project dependencies first.
    pause
    exit /b 1
)

echo Starting SullairLink dashboard at %URL% ...
start "SullairLink Dashboard" "%PYTHON%" -m sullairlink

rem Give the local HTTP server a moment to bind before opening the browser.
timeout /t 2 /nobreak >nul
start "" "%URL%"

endlocal
