@echo off
setlocal
set "STARTUP=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup"
set "LINK=%STARTUP%\Global Help Me Write.lnk"
set "TARGET=%~dp0start_silent.vbs"
set "WORKDIR=%~dp0"

if exist "%LINK%" (
    del /f "%LINK%"
    if exist "%LINK%" (
        echo Failed to remove: "%LINK%"
    ) else (
        echo Windows Startup: DISABLED
        echo Removed: "%LINK%"
    )
) else (
    if not exist "%~dp0.venv\Scripts\pythonw.exe" (
        echo Missing .venv\Scripts\pythonw.exe. Run setup first before enabling Startup.
        pause
        exit /b 1
    )
    powershell -NoProfile -Command "$s = (New-Object -ComObject WScript.Shell).CreateShortcut($env:LINK); $s.TargetPath = ($env:SystemRoot + '\System32\wscript.exe'); $s.Arguments = ([char]34 + $env:TARGET + [char]34); $s.WorkingDirectory = $env:WORKDIR; $s.Save()"
    if exist "%LINK%" (
        echo Windows Startup: ENABLED
        echo Created: "%LINK%"
    ) else (
        echo Failed to create Startup shortcut.
    )
)
echo.
pause
