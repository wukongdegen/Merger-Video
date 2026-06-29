@echo off
echo ========================================
echo    Video Merger Pro - Dang khoi dong...
echo ========================================

:: Kiem tra Python
python --version >nul 2>&1
if errorlevel 1 (
    echo [LOI] Khong tim thay Python! Hay cai Python 3.8+
    pause
    exit /b 1
)

:: Cai thu vien neu chua co
echo [*] Kiem tra thu vien...
pip show flask >nul 2>&1
if errorlevel 1 (
    echo [*] Dang cai Flask...
    pip install flask flask-cors
)

:: Chay app
echo [*] Dang khoi dong server...
echo [*] Mo trinh duyet tai: http://localhost:5000
python app.py

pause
