@echo off
setlocal
cd /d "%~dp0"
rem One-time: installs the build tools and PostgreSQL 16 inside Ubuntu, as root. No Docker needed.
wsl.exe --distribution Ubuntu-24.04 --user root --exec bash ./ubuntu-prereqs.sh
if errorlevel 1 echo Check the error above and the instructions in README.md.
pause
