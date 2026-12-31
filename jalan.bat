@echo off
rem ============================================================
rem  JALANKAN SEMUA: cari lowongan -> nilai -> detail -> surat -> lamar
rem  Butuh: Chrome (start-chrome.bat) sudah jalan & sudah login.
rem ============================================================
setlocal
cd /d "%~dp0"
chcp 65001 >nul
set "PY=.venv\Scripts\python.exe"
rem Portal yang gagal (login habis, Cloudflare) dilewati, portal lain tetap jalan.
set STEP=
set JS_GAGAL=
set LI_GAGAL=

if not exist "%PY%" (
  echo .venv belum ada. Jalankan setup.bat dulu.
  if not defined AUTOAPPLY_NO_PAUSE pause
  exit /b 1
)

echo === 1. Cari lowongan JobStreet ===
set STEP=1-jobstreet_cdp
"%PY%" jobstreet_cdp.py --pages 2 || set "JS_GAGAL=1-jobstreet_cdp"

echo.
echo === 2. Cari lowongan LinkedIn ===
set STEP=2-discover-linkedin
"%PY%" discover.py -p linkedin || set "LI_GAGAL=2-discover-linkedin"

echo.
echo === 3. Ambil deskripsi lowongan LinkedIn ===
set STEP=3-enrich-linkedin
if defined LI_GAGAL echo Dilewati karena langkah %LI_GAGAL% gagal.
if not defined LI_GAGAL (
  "%PY%" enrich.py || set "LI_GAGAL=3-enrich-linkedin"
)

echo.
echo === 4. Nilai awal & pilih CV terbaik ===
set STEP=4-score-awal
"%PY%" score.py --rescore --top 10
if errorlevel 1 goto :gagal

echo.
echo === 5. Ambil deskripsi lowongan JobStreet (skor lebih akurat) ===
set STEP=5-jobstreet_detail
if defined JS_GAGAL echo Dilewati karena langkah %JS_GAGAL% gagal.
if not defined JS_GAGAL (
  "%PY%" jobstreet_detail.py --limit 60 || set "JS_GAGAL=5-jobstreet_detail"
)

echo.
echo === 6. Nilai ulang dengan deskripsi lengkap ===
set STEP=6-score-rescore
"%PY%" score.py --rescore --top 10
if errorlevel 1 goto :gagal

echo.
echo === 6b. Nilai kecocokan dengan AI, kalau diaktifkan ===
set STEP=6b-ai_review
"%PY%" ai_review.py || echo Penilaian AI gagal, lanjut dengan skor biasa.

echo.
echo === 7. Buat surat lamaran ===
set STEP=7-coverletter
"%PY%" coverletter.py --top 80
if errorlevel 1 goto :gagal

echo.
echo === 8. Lamar otomatis di JobStreet (maks sesuai kuota harian) ===
set STEP=8-batch_apply
if defined JS_GAGAL echo Dilewati karena langkah %JS_GAGAL% gagal.
if not defined JS_GAGAL (
  "%PY%" batch_apply.py --min-score 45 --min-gap 90 --max-gap 240 || set "JS_GAGAL=8-batch_apply"
)

echo.
echo === 9. Periksa lowongan LinkedIn yang bisa Easy Apply ===
set STEP=9-linkedin_probe
if defined LI_GAGAL echo Dilewati karena langkah %LI_GAGAL% gagal.
if not defined LI_GAGAL (
  "%PY%" apply_linkedin.py --probe 15 --min-score 45 || set "LI_GAGAL=9-linkedin_probe"
)

echo.
echo === 10. Siapkan Easy Apply sampai halaman Review (belum dikirim) ===
set STEP=10-linkedin_queue
if defined LI_GAGAL echo Dilewati karena langkah %LI_GAGAL% gagal.
if not defined LI_GAGAL (
  "%PY%" apply_linkedin.py --queue 3 --min-score 45 || set "LI_GAGAL=10-linkedin_queue"
)

echo.
echo === 11. Lihat yang menunggu persetujuan kamu ===
set STEP=11-linkedin_list
"%PY%" apply_linkedin.py --list
if errorlevel 1 goto :gagal

echo.
echo === 12. Notifikasi ringkasan (opsional; tanpa env Telegram hanya cetak) ===
set STEP=12-notify
"%PY%" notify.py
if errorlevel 1 goto :gagal

goto :selesai

:gagal
echo.
echo ============================================================
echo  PIPELINE BERHENTI di langkah %STEP%.
echo  Perbaiki penyebabnya (lihat pesan di atas / README bagian 13)
echo  lalu jalankan ulang jalan.bat — data yang sudah tersimpan aman.
echo ============================================================
if not defined AUTOAPPLY_NO_PAUSE pause
exit /b 1

:selesai
echo.
echo Selesai. Untuk mengirim LinkedIn setelah Review:
echo    .venv\Scripts\python.exe apply_linkedin.py --approve JOB_ID
echo Cek konfigurasi kapan saja:
echo    .venv\Scripts\python.exe preflight.py --check-db
if defined JS_GAGAL echo PERHATIAN: JobStreet berhenti di langkah %JS_GAGAL%. Lihat pesannya di atas.
if defined LI_GAGAL echo PERHATIAN: LinkedIn berhenti di langkah %LI_GAGAL%. Lihat pesannya di atas.
if not defined AUTOAPPLY_NO_PAUSE pause
if defined JS_GAGAL exit /b 1
if defined LI_GAGAL exit /b 1
exit /b 0
