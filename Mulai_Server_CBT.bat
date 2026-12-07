@echo off
chcp 65001 >nul
title CBT Ujian Sekolah - Server Offline Windows & Android LAN
cd /d "%~dp0"

echo ==============================================================
echo   CBT UJIAN SEKOLAH (100%% OFFLINE) - DEPLOY WINDOWS ^& ANDROID
echo ==============================================================
echo.

if not exist ".venv\Scripts\python.exe" (
    echo [1/3] Membuat virtual environment (.venv)...
    python -m venv .venv
    if errorlevel 1 (
        echo [ERROR] Python tidak ditemukan. Instal Python 3.10+ terlebih dahulu.
        pause
        exit /b 1
    )
)

".venv\Scripts\python.exe" -c "import flask, openpyxl" >nul 2>&1
if errorlevel 1 (
    echo [2/3] Menginstal dependensi backend (Flask, OpenPyXL, Werkzeug)...
    ".venv\Scripts\pip.exe" install -r backend\requirements.txt
    if errorlevel 1 (
        echo [ERROR] Gagal menginstal dependensi. Pastikan koneksi internet aktif saat instalasi pertama.
        pause
        exit /b 1
    )
)

echo [3/3] Menjalankan server CBT di port 5000...
echo       Tips: Jika HP Android tidak bisa mengakses IP LAN, jalankan
echo       "Buka_Firewall_Android_LAN.bat" (Klik Kanan -^> Run as Administrator) sekali saja.
echo.

start "" cmd /c "timeout /t 2 /nobreak >nul & start http://localhost:5000"
".venv\Scripts\python.exe" backend\app.py
pause
