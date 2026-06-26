@echo off
setlocal

echo =============================================
echo   CAMCHECK SETUP - AUTO START (HKCU RUN)
echo =============================================
echo.

cd /d "%~dp0"

set "TASK_NAME=CamCheck_AutoStart"
set "RUN_KEY=HKCU\Software\Microsoft\Windows\CurrentVersion\Run"
set "STARTUP_FILE=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\CamCheck_AutoStart.vbs"

echo Dang ky HKCU Run...
reg add "%RUN_KEY%" /v "%TASK_NAME%" /t REG_SZ /d "wscript.exe \"%~dp0start_silent.vbs\"" /f >nul 2>&1

if errorlevel 1 (
    echo [ERROR] Khong dang ky duoc HKCU Run.
    pause
    exit /b 1
)

echo [OK] HKCU Run da dang ky: %TASK_NAME%

if exist "%STARTUP_FILE%" (
    del "%STARTUP_FILE%" >nul 2>&1
)

if exist "%STARTUP_FILE%" (
    echo [WARN] Khong xoa duoc Startup file cu: %STARTUP_FILE%
) else (
    echo [OK] Da go Startup fallback de tranh chay trung.
)

echo.
echo =============================================
echo SETUP HOAN TAT
echo =============================================
echo.
echo  - Auto start se chay khi dang nhap Windows.
echo  - De test ngay: double-click start_silent.vbs
echo.
pause
