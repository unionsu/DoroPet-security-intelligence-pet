@echo off
rem ============================================================
rem  Doro Pet one-click uninstaller launcher (ASCII only on purpose)
rem  Copy the worker script out of the install folder first, so it
rem  can safely delete the whole folder including its own source.
rem  All arguments go through environment variables: safe for
rem  Chinese paths, spaces and special characters.
rem ============================================================
setlocal
set "DORO_APP_DIR=%~dp0"
set "DORO_UNINST_DIR=%TEMP%\DoroPetUninstall_%RANDOM%"
if not exist "%DORO_UNINST_DIR%" mkdir "%DORO_UNINST_DIR%" 2>nul
copy /y "%~dp0_internal\uninstall\uninstaller.ps1" "%DORO_UNINST_DIR%\uninstaller.ps1" >nul 2>nul
if not exist "%DORO_UNINST_DIR%\uninstaller.ps1" (
    echo.
    echo   [Doro] Cannot find uninstaller.ps1.
    echo   The package may be damaged. You can just delete this folder manually.
    echo.
    pause
    exit /b 1
)
set "DORO_CONFIRMED=0"
set "DORO_FROM_LAUNCHER=1"
rem /min only hides the console host; the WinForms confirm dialog still shows normally.
start "" /min powershell.exe -NoProfile -STA -ExecutionPolicy Bypass -File "%DORO_UNINST_DIR%\uninstaller.ps1"
endlocal
exit /b 0
