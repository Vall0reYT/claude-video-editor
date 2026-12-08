@echo off
chcp 65001 >nul
title Monteur claudecut
cd /d "%~dp0"
python -c "import claudecut" 2>nul || (
  echo Installation de claudecut...
  python -m pip install -e . || goto :err
)
where ffmpeg >nul 2>nul || (
  echo FFmpeg est introuvable. Installez-le avec :  winget install ffmpeg
  goto :err
)
python -m claudecut app
goto :eof
:err
echo.
echo Le monteur n a pas pu demarrer. Lisez le message ci-dessus.
pause
