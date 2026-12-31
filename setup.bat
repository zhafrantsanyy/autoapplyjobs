@echo off
rem ============================================================
rem  SETUP SEKALI SAJA - install semua kebutuhan autoapply
rem  Klik dua kali file ini, atau jalankan di PowerShell/CMD
rem ============================================================
cd /d "%~dp0"
chcp 65001 >nul

echo [1/4] Cek Python...
where python >nul 2>nul
if errorlevel 1 (
  echo.
  echo   Python belum terpasang. Download di https://www.python.org/downloads/
  echo   Saat install, centang "Add python.exe to PATH".
  pause
  exit /b 1
)
python --version

echo [2/4] Bikin virtualenv (.venv)...
if not exist .venv (
  python -m venv .venv
)
call .venv\Scripts\activate.bat

echo [3/4] Install library (butuh internet, 1-2 menit)...
python -m pip install --upgrade pip >nul
pip install playwright requests==2.34.2 pyyaml==6.0.4 pymupdf openpyxl

echo [4/4] Cek import...
python -c "import playwright, requests, yaml, fitz, openpyxl; print('  semua library OK')"

if not exist data mkdir data
if not exist out\coverletters mkdir out\coverletters
if not exist out\briefs mkdir out\briefs

echo.
echo ============================================================
echo  SELESAI. Langkah berikutnya:
echo   1. Edit profile.yaml   (nama, email, skill, posisi yang dicari)
echo   2. Edit screening.yaml (gaji, universitas, perusahaan sekarang)
echo   3. Taruh file PDF CV kamu di folder cv\
echo   4. Jalankan:  .venv\Scripts\python.exe cv_index.py --scan
echo   5. Jalankan:  start-chrome.bat  lalu login JobStreet + LinkedIn
echo   6. Jalankan:  jalan.bat
echo ============================================================
pause
