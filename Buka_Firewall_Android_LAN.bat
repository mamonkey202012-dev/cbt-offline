@echo off
chcp 65001 >nul
title Buka Firewall Port 5000 untuk Akses Android LAN

net session >nul 2>&1
if errorlevel 1 (
    echo Meminta izin Administrator untuk membuka Port 5000 di Windows Firewall...
    powershell -Command "Start-Process '%~f0' -Verb RunAs"
    exit /b
)

echo Menambahkan aturan Windows Defender Firewall untuk CBT Offline (TCP Port 5000)...
netsh advfirewall firewall delete rule name="CBT Offline Server Port 5000" >nul 2>&1
netsh advfirewall firewall add rule name="CBT Offline Server Port 5000" dir=in action=allow protocol=TCP localport=5000 profile=any

if errorlevel 1 (
    echo [ERROR] Gagal menambahkan aturan firewall.
) else (
    echo [SUKSES] Port 5000 terbuka! HP Android di jaringan Wi-Fi / LAN yang sama kini bisa mengakses server CBT.
)
echo.
pause
