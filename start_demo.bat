@echo off
cd /d "%~dp0"
if exist "%~dp0AIQuadPet.exe" (
  start "" "%~dp0AIQuadPet.exe" --demo
  exit /b
)
set "PYW=%LOCALAPPDATA%\Python\pythoncore-3.14-64\pythonw.exe"
if not exist "%PYW%" set "PYW=pythonw"
start "" "%PYW%" "%~dp0ai_quad_pet.py" --demo
