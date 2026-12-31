@echo off
rem ============================================================
rem  Buka dashboard AutoApply di browser (http://127.0.0.1:8765).
rem  Hanya bisa dibuka dari laptop ini. Biarkan jendela ini terbuka.
rem ============================================================
setlocal
cd /d "%~dp0"
chcp 65001 >nul
if not exist ".venv\Scripts\python.exe" (
  echo .venv belum ada. Jalankan setup.bat dulu.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" dashboard.py
if errorlevel 1 pause
