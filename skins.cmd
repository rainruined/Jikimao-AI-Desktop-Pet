@echo off
setlocal
cd /d "%~dp0"
set "TEMP=%~dp0.runtime\temp"
set "TMP=%TEMP%"
if not exist "%TEMP%\" mkdir "%TEMP%"
set "PYTHONUTF8=1"
if not defined JIKIMAO_INSTALLED_ROOT set "JIKIMAO_INSTALLED_ROOT=%~dp0..\jikimao"
"%JIKIMAO_INSTALLED_ROOT%\body\jikimao-server\.venv\Scripts\python.exe" -B "%~dp0tools\skins.py" %*
exit /b %errorlevel%
