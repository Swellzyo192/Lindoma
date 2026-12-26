@echo off
setlocal
if not exist "%~dp0python\python.exe" goto missing
if not exist "%~dp0scripts\build_silero_offline_kit.py" goto missing
"%~dp0python\python.exe" -I -B -X utf8 "%~dp0scripts\build_silero_offline_kit.py" --zip %*
set "rc=%ERRORLEVEL%"
pause
exit /b %rc%
:missing
echo Unpack the complete Lindoma Portable folder first.
pause
exit /b 2
