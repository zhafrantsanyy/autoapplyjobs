@echo off
rem ============================================================
rem  Buka Chrome dengan port debug 9222 + profil terpisah.
rem  Jendela Chrome ini yang dipakai bot untuk melamar.
rem  Login JobStreet dan LinkedIn SEKALI di jendela ini,
rem  setelah itu biarkan tetap login (jangan pakai Logout).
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
echo Chrome dibuka dengan port debug 9222.
echo Login ke id.jobstreet.com dan www.linkedin.com di jendela itu.
timeout /t 3 >nul
