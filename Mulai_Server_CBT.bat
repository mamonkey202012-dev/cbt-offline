@echo off
chcp 65001 >nul
setlocal enabledelayedexpansion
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

for /f "usebackq delims=" %%I in (`".venv\Scripts\python.exe" -c "import socket; s=socket.socket(socket.AF_INET,socket.SOCK_DGRAM); s.connect(('10.255.255.255',1)); print(s.getsockname()[0]); s.close()" 2^>nul`) do set "LAN_IP=%%I"
if "%LAN_IP%"=="" set "LAN_IP=127.0.0.1"
set "LAN_URL=http://%LAN_IP%:5000"

echo [3/3] IP LAN terdeteksi otomatis sesuai jaringan saat ini:
echo       Komputer Server : http://localhost:5000
echo       HP Android/LAN  : %LAN_URL%
echo %LAN_URL%| clip
echo       (Link %LAN_URL% sudah otomatis disalin ke clipboard - tinggal Ctrl+V)
echo.
echo       Tips: Jika pindah Wi-Fi/Hotspot, jalankan "Cek_Link_Android_LAN.bat"
echo             atau klik "Refresh IP" di http://localhost:5000.
echo.

start "" cmd /c "timeout /t 2 /nobreak >nul & start http://localhost:5000"
".venv\Scripts\python.exe" backend\app.py
pause
