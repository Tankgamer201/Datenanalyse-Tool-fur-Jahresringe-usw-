@echo off
rem デスクトップのアイコンを使わずに、直接起動したいとき用
cd /d "%~dp0"
py -3 --version >nul 2>nul
if not errorlevel 1 (
  start "" pyw -3 "%~dp0dft_app.py"
) else (
  start "" pythonw "%~dp0dft_app.py"
)
