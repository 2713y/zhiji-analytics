@echo off
rem One-click local start (double-click me). Prefers PowerShell 7, falls back to Windows PowerShell.
setlocal
cd /d "%~dp0"
where pwsh >nul 2>nul
if %ERRORLEVEL%==0 (
  pwsh -NoProfile -ExecutionPolicy Bypass -File "%~dp0start-local.ps1" %*
) else (
  powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start-local.ps1" %*
)
pause
