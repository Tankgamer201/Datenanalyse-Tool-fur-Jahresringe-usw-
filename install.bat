@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Datenanalyse-Tool: Setup
echo ==========================================
echo  Datenanalyse-Tool für Jahresringe usw
echo  セットアップ (初回だけ)
echo ==========================================
echo.
set "PY="
py -3 --version >nul 2>nul
if not errorlevel 1 set "PY=py -3"
if not defined PY (
  python --version >nul 2>nul
  if not errorlevel 1 set "PY=python"
)
if not defined PY goto nopython
%PY% setup_shortcut.py
exit /b

:nopython
echo Python が見つかりません。自動でインストールを試します...
echo.
winget --version >nul 2>nul
if errorlevel 1 goto manual
winget install -e --id Python.Python.3.12 --accept-package-agreements --accept-source-agreements
echo.
echo Python をインストールしました。この画面を閉じて、もう一度 install.bat をダブルクリックしてください。
goto end

:manual
echo 自動インストールが使えません。次のページから Python をインストールしてください。
echo (最初の画面で「Add python.exe to PATH」にチェックを入れてください)
echo https://www.python.org/downloads/
start https://www.python.org/downloads/

:end
echo.
pause
