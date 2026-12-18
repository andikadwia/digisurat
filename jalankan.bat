@echo off
REM DigiSurat — jalankan dari folder arsip-surat (hasil clone repo baru).
REM Sekali jalan: buat venv, install requirements, jalankan Flask di http://127.0.0.1:5000
REM Sebelum pertama kali: MySQL jalan, database kosong "arsip_surat" sudah dibuat.
REM Tabel + akun/kategori awal dibuat otomatis oleh app.py saat pertama jalan.
cd /d "%~dp0"
python --version >nul 2>&1
if errorlevel 1 (
  echo Python tidak ditemukan. Install Python dulu, centang "Add python.exe to PATH".
  pause
  exit /b 1
)
if not exist ".venv\Scripts\python.exe" (
  echo Membuat venv...
  python -m venv .venv
)
call .venv\Scripts\activate.bat
echo Install requirements (hanya pertama kali / kalau ada yang baru)...
pip install -r requirements.txt
echo.
echo Menjalankan DigiSurat di http://127.0.0.1:5000
python app.py
pause
