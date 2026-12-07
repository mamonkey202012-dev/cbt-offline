@echo off
chcp 65001 >nul
title Cek Link IP LAN / Android - CBT Offline
cd /d "%~dp0"

set "PY_CMD=python"
if exist ".venv\Scripts\python.exe" set "PY_CMD=.venv\Scripts\python.exe"

for /f "usebackq delims=" %%I in (`"%PY_CMD%" -c "import socket; s=socket.socket(socket.AF_INET,socket.SOCK_DGRAM); s.connect(('10.255.255.255',1)); print(s.getsockname()[0]); s.close()" 2^>nul`) do set "LAN_IP=%%I"
if "%LAN_IP%"=="" set "LAN_IP=127.0.0.1"
set "LAN_URL=http://%LAN_IP%:5000"

echo ==============================================================
echo   LINK AKSES CBT OFFLINE (JARINGAN SAAT INI)
echo ==============================================================
echo   Komputer Server (Windows) : http://localhost:5000
echo   HP Android / Siswa / Guru : %LAN_URL%
echo ==============================================================
echo.
echo %LAN_URL%| clip
echo Link %LAN_URL% sudah otomatis disalin ke clipboard (Ctrl+V).
echo.
pause
