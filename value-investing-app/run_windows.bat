@echo off
setlocal
set "ROOT=%~dp0"
cd /d "%ROOT%"

if not exist ".venv\Scripts\python.exe" (
	echo App is not set up yet. Run setup_windows.bat first.
	pause
	exit /b 1
)

".venv\Scripts\python.exe" -m app.main
if errorlevel 1 (
	echo.
	echo The app exited with an error. See the message above.
	pause
	exit /b 1
)
