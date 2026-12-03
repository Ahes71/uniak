@echo off
setlocal
cd /d "%~dp0"
py -3 --version >nul 2>nul
if not errorlevel 1 (
  py -3 server.py
) else (
  python server.py
)
if errorlevel 1 (
  echo Sunucu baslatilamadi. Hata mesajini yukarida gorebilirsiniz.
  pause
)
endlocal
