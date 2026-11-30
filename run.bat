@echo off
REM WinCleaner launcher
cd /d "%~dp0"
python "%~dp0cleaner.py" %*
if errorlevel 1 pause
