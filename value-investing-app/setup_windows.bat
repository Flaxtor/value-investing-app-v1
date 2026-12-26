@echo off
setlocal
set "ROOT=%~dp0"
set "PYTHON_CMD="
cd /d "%ROOT%"

py -3.11 -c "import sys; raise SystemExit(sys.version_info < (3, 11))" >nul 2>nul
if not errorlevel 1 set "PYTHON_CMD=py -3.11"

if not defined PYTHON_CMD (
	py -3 -c "import sys; raise SystemExit(sys.version_info < (3, 11))" >nul 2>nul
	if not errorlevel 1 set "PYTHON_CMD=py -3"
)

if not defined PYTHON_CMD (
	for %%P in (python python3) do (
		if not defined PYTHON_CMD (
			%%P -c "import sys; raise SystemExit(sys.version_info < (3, 11))" >nul 2>nul
			if not errorlevel 1 set "PYTHON_CMD=%%P"
		)
	)
)

if not defined PYTHON_CMD (
	echo Python 3.11 or newer was not found. Install it from https://www.python.org/downloads/windows/
	echo In the installer, enable the option to add Python to PATH. The Python Launcher is optional.
	echo Alternatively, open Command Prompt and run: winget install --id Python.Python.3.11 --exact
	echo After installation, close and reopen this window, then run setup_windows.bat again.
	pause
	exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
	call %PYTHON_CMD% -m venv ".venv"
	if errorlevel 1 goto :failed
)

".venv\Scripts\python.exe" -m pip install --upgrade pip
if errorlevel 1 goto :failed
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto :failed

echo.
echo Setup complete. Start the app with run_windows.bat.
pause
exit /b 0

:failed
echo.
echo Setup failed. Check the error above and try again.
pause
exit /b 1
