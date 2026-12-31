@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
	echo The virtual environment is missing. Run setup_windows.bat first.
	pause
	exit /b 1
)

".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 exit /b 1

".venv\Scripts\python.exe" -m PyInstaller -y --noconsole --clean --name AIVA-Desktop --distpath dist --workpath build --onedir --add-data "config;config" build_launcher.py
if errorlevel 1 exit /b 1

echo.
echo Desktop executable built at:
echo %CD%\dist\AIVA-Desktop\AIVA-Desktop.exe
pause
exit /b 0
