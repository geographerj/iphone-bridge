@echo off
rem Installs the Python packages and creates the Start menu and Desktop shortcuts.
cd /d "%~dp0"
python -m pip install -r requirements.txt || goto :fail
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0make_shortcuts.ps1" || goto :fail
echo.
echo Done. Open iPhone Bridge from the Start menu.
pause
exit /b 0
:fail
echo.
echo Setup did not finish. Read the message above.
pause
exit /b 1
