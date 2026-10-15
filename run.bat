@echo off
rem ==========================================================================
rem  ECJTU Campus Network Connection launcher
rem --------------------------------------------------------------------------
rem  IMPORTANT: keep this file PURE ASCII (no Chinese characters).
rem
rem  Why? cmd.exe parses .bat files using the system ANSI code page and reads
rem  them line by line using byte offsets. If this file contains non-ASCII
rem  characters (e.g. Chinese comments) AND we switch the code page with
rem  "chcp 65001", the byte offsets shift, cmd.exe gets out of sync, and every
rem  following line is executed as garbage. That failure was reproduced here:
rem      '01' is not recognized as an internal or external command
rem      several lines of garbled CJK text, also rejected as commands
rem
rem  Chinese text is fine inside the Python GUI and inside Python's own console
rem  output (utf-8 below takes care of that) -- it is only .bat files that must
rem  stay ASCII.
rem ==========================================================================

rem  Switch console to UTF-8 so that Python's Chinese output shows correctly.
rem  Safe here precisely because this file contains no non-ASCII bytes.
chcp 65001 >nul

rem  %~dp0 = the folder containing this file. /d also switches drive letters,
rem  so the working directory is always the project root no matter where you
rem  double-click from or which drive the project lives on.
cd /d "%~dp0"

rem  Make sure Python writes its console output as UTF-8.
set PYTHONIOENCODING=utf-8

where python >nul 2>nul
if errorlevel 1 goto nopython

echo Starting ECJTU Campus Network Connection ...
python main.py
set NC_EXIT=%errorlevel%
if not "%NC_EXIT%"=="0" goto failed
exit /b 0

:nopython
echo.
echo  [ERROR] Python was not found on this computer.
echo.
echo  Please install Python 3 from https://www.python.org/downloads/
echo  and be sure to tick "Add python.exe to PATH" during the setup.
echo  Then double-click run.bat again.
echo.
pause
exit /b 1

:failed
echo.
echo  [ERROR] ECJTU Campus Network Connection exited with code %NC_EXIT%.
echo  See the messages above for details.
echo.
pause
exit /b 1
