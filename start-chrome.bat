@echo off
rem ============================================================
rem  Buka Chrome dengan port debug 9222 + profil terpisah.
rem  Jendela Chrome ini yang dipakai bot untuk melamar.
rem  Login JobStreet dan LinkedIn SEKALI di jendela ini,
rem  setelah itu biarkan tetap login (jangan pakai Logout).
rem  Port debug hanya listen di localhost (127.0.0.1).
rem ============================================================
setlocal
set "CHROME=%ProgramFiles%\Google\Chrome\Application\chrome.exe"
if not exist "%CHROME%" set "CHROME=%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe"
if not exist "%CHROME%" (
  echo Chrome tidak ditemukan. Install Google Chrome dulu.
  pause
  exit /b 1
)

start "" "%CHROME%" --remote-debugging-port=9222 --user-data-dir="%USERPROFILE%\chrome-jobapply"
echo Chrome dibuka. Menunggu port debug 9222 aktif...
powershell -NoProfile -Command "for ($i=0; $i -lt 20; $i++) { try { $r = Invoke-WebRequest -UseBasicParsing 'http://127.0.0.1:9222/json/version' -TimeoutSec 2; if ($r.StatusCode -eq 200) { exit 0 } } catch {}; Start-Sleep -Milliseconds 500 }; exit 1"
if errorlevel 1 (
  echo.
  echo   Port debug 9222 belum merespons. Tutup semua Chrome lalu jalankan ulang file ini.
  echo   Jangan pakai profil Chrome harian untuk bot.
  pause
) else (
  echo Siap: port debug 9222 aktif.
  echo Login ke id.jobstreet.com dan www.linkedin.com di jendela Chrome yang baru terbuka.
)
