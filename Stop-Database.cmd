@echo off
setlocal
cd /d "%~dp0"
wsl.exe --distribution Ubuntu-24.04 --exec bash ./windows.sh stop-db
if errorlevel 1 echo Check the error above and the instructions in README.md.
pause
