@echo off
setlocal

echo =============================================
echo   CAMCHECK WEB APP
echo =============================================

python --version >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Python not found. Install Python 3.11 first.
    pause
    exit /b 1
)

python -c "import flask" >nul 2>&1
if errorlevel 1 (
    echo [ERROR] Flask is missing in current Python.
    echo [HINT ] Run SETUP.bat once to install dependencies.
    pause
    exit /b 1
)

echo.
echo [INFO] Start server at:
echo   Local: http://127.0.0.1:5000
echo   LAN  : http://YOUR-LAN-IP:5000
echo.

python app.py
