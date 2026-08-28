@echo off
setlocal
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0start-h6199.ps1" %*
if errorlevel 1 (
    echo.
    echo H6199 Studio could not be started.
    pause
)
endlocal
