@echo off
rem ============================================================
rem  JALURKAN SEMUA: cari lowongan -> nilai -> surat -> lamar
rem  Butuh: Chrome (start-chrome.bat) sudah jalan & sudah login.
rem ============================================================
cd /d "%~dp0"
chcp 65001 >nul
set PY=.venv\Scripts\python.exe

if not exist "%PY%" (
  echo .venv belum ada. Jalankan setup.bat dulu.
  pause
  exit /b 1
)

echo === 1. Cari lowongan JobStreet (2 halaman keyword) ===
%PY% jobstreet_cdp.py --pages 2

echo.
echo === 2. Ambil deskripsi lowongan (skor lebih akurat) ===
%PY% jobstreet_detail.py --limit 60

echo.
echo === 3. Cari lowongan LinkedIn ===
%PY% discover.py -p linkedin
%PY% enrich.py

echo.
echo === 4. Nilai & pilih CV terbaik per lowongan ===
%PY% score.py --rescore --top 5

echo.
echo === 5. Buat surat lamaran ===
%PY% coverletter.py --top 80

echo.
echo === 6. Lamar otomatis di JobStreet (maks sesuai kuota harian) ===
%PY% batch_apply.py --min-score 45 --min-gap 90 --max-gap 240

echo.
echo === 7. Periksa lowongan LinkedIn yang bisa Easy Apply ===
%PY% apply_linkedin.py --probe 15 --min-score 45

echo.
echo === 8. Siapkan Easy Apply sampai halaman Review (belum dikirim) ===
%PY% apply_linkedin.py --queue 3 --min-score 45

echo.
echo === 9. Lihat yang menunggu persetujuan kamu ===
%PY% apply_linkedin.py --list

echo.
echo Selesai. Untuk mengirim LinkedIn setelah Review:
echo    .venv\Scripts\python.exe apply_linkedin.py --approve JOB_ID
pause
