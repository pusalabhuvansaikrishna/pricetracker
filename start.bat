@echo off
rem Start Price Tracker locally. Double-click this file, or run: start.bat [-Port 3001] [-BackendPort 8001] [-NoBrowser] [-Rebuild]
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0start.ps1" %*
if errorlevel 1 pause
