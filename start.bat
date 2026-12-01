@echo off
cd /d "%~dp0"
if not exist "%~dp0.venv\Scripts\python.exe" (
    echo Missing .venv\Scripts\python.exe. Create the virtual environment first.
    pause
    exit /b 1
)
"%~dp0.venv\Scripts\python.exe" "%~dp0app.py"
if %errorlevel% neq 0 pause
