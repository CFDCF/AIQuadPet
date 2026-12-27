@echo off
cd /d "%~dp0"
set "PY=%LOCALAPPDATA%\Python\pythoncore-3.14-64\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" -m PyInstaller --noconfirm --clean --noconsole --onefile --runtime-tmpdir "%%LOCALAPPDATA%%\AIQuadPet\runtime" --name AIQuadPet --icon assets\pet.ico --add-data "assets;assets" --hidden-import cryptography.hazmat.primitives.ciphers.aead --hidden-import pystray._win32 ai_quad_pet.py
if errorlevel 1 exit /b 1
copy /Y "dist\AIQuadPet.exe" "AIQuadPet.exe" >nul
if errorlevel 1 (
  echo Copy failed: quit the running pet, then copy dist\AIQuadPet.exe here.
  exit /b 1
)
echo.
echo Build finished: AIQuadPet.exe
pause
