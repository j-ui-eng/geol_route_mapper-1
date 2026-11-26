@echo off
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0reinstall.ps1" %*
if %ERRORLEVEL% neq 0 pause
