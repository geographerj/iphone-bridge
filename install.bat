@echo off
rem Double-click to install or update iPhone Bridge. Works on its own: if install.ps1 is not next to this
rem file, it fetches the current one from GitHub.
set "PS1=%~dp0install.ps1"
if not exist "%PS1%" (
  set "PS1=%TEMP%\iphone-bridge-install.ps1"
  powershell -NoProfile -ExecutionPolicy Bypass -Command "Invoke-WebRequest -UseBasicParsing -Uri 'https://raw.githubusercontent.com/geographerj/iphone-bridge/main/install.ps1' -OutFile '%TEMP%\iphone-bridge-install.ps1'" || goto :fail
)
powershell -NoProfile -ExecutionPolicy Bypass -File "%PS1%" || goto :fail
echo.
pause
exit /b 0
:fail
echo.
echo The install did not finish. Read the message above.
pause
exit /b 1
