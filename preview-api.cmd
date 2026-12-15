@echo off
setlocal
cd /d "%~dp0"
set "JIKIMAO_DEV_PREVIEW=1"
set "TEMP=%~dp0.runtime\temp"
set "TMP=%TEMP%"
set "TMPDIR=%TEMP%"
set "XDG_CACHE_HOME=%~dp0.runtime\cache"
if not exist "%TEMP%\" mkdir "%TEMP%"
if not exist "%TEMP%\" exit /b 1
set "JIKIMAO_AGY_ONLY="
set "PET_LAUNCHER_CONFIG="
set "VITE_DEV_SERVER_URL="
set "ELECTRON_RUN_AS_NODE="
set "PET_TOP_GUARD_SCRIPT="
set "JIKIMAO_BRAIN=api"
if not defined JIKIMAO_PROVIDER if not defined JIKIMAO_PROXY set "JIKIMAO_PROVIDER=gemini"
set "JIKIMAO_AGY_MODEL=%~dp0body\jikimao-server\live2d-models\jikimao\Gemini_Chan.model3.json"
start "" /D "%~dp0client" "%~dp0client\jikimao-pet.exe"
