@echo off
REM Compila WinCleaner en un unico .exe (pide admin al abrirse)
cd /d "%~dp0"
python -m pip install --upgrade pyinstaller || goto :error
python -m PyInstaller --noconfirm --onefile --windowed --uac-admin --name WinCleaner cleaner.py || goto :error
echo.
echo Listo: dist\WinCleaner.exe
pause
exit /b 0

:error
echo Error al compilar.
pause
exit /b 1
