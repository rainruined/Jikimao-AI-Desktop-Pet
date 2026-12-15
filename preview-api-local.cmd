@echo off
setlocal
set "JIKIMAO_PROVIDER=gemini"
set "JIKIMAO_USE_INSTALLED_GEMINI=1"
set "JIKIMAO_PROXY="
set "JIKIMAO_KEY="
set "GEMINI_API_KEY="
call "%~dp0preview-api.cmd"
