@echo off
REM WTP Operator Windows Launcher (Batch wrapper)
REM Runs the PowerShell launcher script

set "SCRIPT_DIR=%~dp0"
set "PROJECT_ROOT=%SCRIPT_DIR%.."

echo WTP Operator Launcher
echo =====================
echo.

REM Check if Python is available
python --version >nul 2>&1
if errorlevel 1 (
    echo ERROR: Python not found in PATH
    echo Please install Python 3.12+ from https://python.org
    pause
    exit /b 1
)

echo Found Python:
python --version

echo.
echo Launching PowerShell installer...
echo.

powershell -ExecutionPolicy Bypass -File "%SCRIPT_DIR%launch_wtp_operator.ps1" -RunMode menu

echo.
echo Press any key to exit...
pause >nul