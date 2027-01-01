@echo off
rem ============================================================
rem  SETUP SEKALI SAJA - install semua kebutuhan autoapply
rem  Klik dua kali file ini, atau jalankan di PowerShell/CMD
rem ============================================================
setlocal
cd /d "%~dp0"
chcp 65001 >nul

echo [1/4] Cek Python 3.11+...
where python >nul 2>nul
if errorlevel 1 (
  echo.
  echo   Python belum terpasang. Download di https://www.python.org/downloads/
  echo   Saat install, centang "Add python.exe to PATH".
  pause
  exit /b 1
)
python -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)"
if errorlevel 1 (
  echo.
  echo   Versi Python terlalu lama. AutoApply butuh Python 3.11 atau lebih baru.
  pause
  exit /b 1
)
python --version

echo [2/4] Bikin virtualenv (.venv)...
if not exist .venv (
  python -m venv .venv
  if errorlevel 1 (
    echo   Gagal membuat virtualenv.
    pause
    exit /b 1
  )
)

echo [3/4] Install library (butuh internet, 1-2 menit)...
.venv\Scripts\python.exe -m pip install --upgrade pip >nul
.venv\Scripts\python.exe -m pip install -r requirements.txt
if errorlevel 1 (
  echo.
  echo   Gagal install library. Cek koneksi internet lalu jalankan setup.bat lagi.
  pause
  exit /b 1
)

echo [4/4] Cek import...
.venv\Scripts\python.exe -c "import playwright, requests, yaml, pypdfium2, openpyxl, docx, anthropic, google.auth, google_auth_oauthlib, googleapiclient; print('  semua library OK')"
if errorlevel 1 (
  echo.
  echo   Ada library yang gagal di-import. Jalankan lagi setup.bat.
  pause
  exit /b 1
)

.venv\Scripts\python.exe -c "import core; core.ensure_user_files()"
if not exist data mkdir data
if not exist out\coverletters mkdir out\coverletters
if not exist out\briefs mkdir out\briefs

echo.
echo ============================================================
echo  SELESAI. Cara termudah: double-click dashboard.bat
echo  lalu ikuti daftar "Siapkan dulu" di browser.
echo.
echo  Atau tanpa dashboard:
echo   1. Edit profile.yaml   (nama, email, skill, posisi yang dicari)
echo   2. Edit screening.yaml (gaji, universitas, perusahaan sekarang)
echo   3. Taruh file PDF CV kamu di folder cv\
echo   4. Jalankan:  .venv\Scripts\python.exe cv_index.py --scan
echo   5. Jalankan:  .venv\Scripts\python.exe preflight.py
echo   6. Jalankan:  start-chrome.bat  lalu login JobStreet + LinkedIn
echo   7. Jalankan:  jalan.bat
echo ============================================================
pause
