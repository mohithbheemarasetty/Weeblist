@echo off
REM ============================================================
REM  weeblist - double-click to start the bot.
REM  First run sets everything up; later runs just launch it.
REM  Close this window to stop the bot.
REM ============================================================

REM Always work from the folder this script lives in.
cd /d "%~dp0"

REM --- make sure Python exists ---
where python >nul 2>nul
if errorlevel 1 (
    echo.
    echo [X] Python was not found.
    echo     Install it from https://python.org and tick "Add Python to PATH".
    echo.
    pause
    exit /b 1
)

REM --- first run: build the virtual environment + install deps ---
if not exist ".venv\Scripts\python.exe" (
    echo First run detected - setting things up, this takes a minute...
    python -m venv .venv
    if errorlevel 1 (
        echo [X] Could not create the virtual environment.
        pause
        exit /b 1
    )
    ".venv\Scripts\python.exe" -m pip install --upgrade pip
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt
    if errorlevel 1 (
        echo [X] Could not install dependencies.
        pause
        exit /b 1
    )
    echo Setup complete.
    echo.
)

REM --- make sure the token file exists ---
if not exist ".env" (
    echo.
    echo [X] No .env file found.
    echo     Copy .env.example to .env and paste your bot token into it.
    echo.
    pause
    exit /b 1
)

echo Starting weeblist...  (close this window to stop the bot)
echo.
".venv\Scripts\python.exe" bot.py

echo.
echo weeblist has stopped.
pause
