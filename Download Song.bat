@echo off
chcp 65001 >nul
title Spotify Downloader

set "PROJECT_DIR=%~dp0"
if not exist "%PROJECT_DIR%start.py" set "PROJECT_DIR=C:\Users\Mj\Documents\Test Projects\Spotify downloader\"
cd /d "%PROJECT_DIR%"

if not exist "start.py" (
    echo [!] Could not find start.py in "%PROJECT_DIR%".
    echo.
    pause
    exit /b 1
)

where python >nul 2>&1
if %ERRORLEVEL% EQU 0 (
    set "PY_CMD=python"
) else (
    where py >nul 2>&1
    if %ERRORLEVEL% EQU 0 (
        set "PY_CMD=py"
    ) else (
        echo [!] Python was not found in PATH. Please install Python 3.8+ and try again.
        echo.
        pause
        exit /b 1
    )
)

%PY_CMD% start.py
if errorlevel 1 pause
