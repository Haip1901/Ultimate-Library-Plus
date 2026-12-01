@echo off
setlocal EnableExtensions
set "RC=0"
cd /d "%~dp0"
title Ultimate Library Plus - Build Installer

rem ---------- find Inno Setup (ISCC.exe) ----------
set "ISCC="
if not defined ISCC if exist "%ProgramFiles%\Inno Setup 7\ISCC.exe" set "ISCC=%ProgramFiles%\Inno Setup 7\ISCC.exe"
if not defined ISCC if exist "%ProgramFiles(x86)%\Inno Setup 7\ISCC.exe" set "ISCC=%ProgramFiles(x86)%\Inno Setup 7\ISCC.exe"
if not defined ISCC if exist "%LOCALAPPDATA%\Programs\Inno Setup 7\ISCC.exe" set "ISCC=%LOCALAPPDATA%\Programs\Inno Setup 7\ISCC.exe"
if not defined ISCC if exist "%ProgramFiles%\Inno Setup 6\ISCC.exe" set "ISCC=%ProgramFiles%\Inno Setup 6\ISCC.exe"
if not defined ISCC if exist "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" set "ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if not defined ISCC if exist "%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe" set "ISCC=%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe"
if not defined ISCC for /f "delims=" %%P in ('where iscc 2^>nul') do set "ISCC=%%P"
if not defined ISCC goto :no_inno
if not exist "installer.iss" goto :miss_iss

rem ---------- build the exe, then package the installer ----------
set "NOPAUSE=1"
call build_exe.bat
if errorlevel 1 goto :fail
if not exist "app.ico" goto :miss_icon
echo.
echo Creating the installer...
set "VERARG="
if defined APP_VERSION set "VERARG=/DAppVersion=%APP_VERSION%"
"%ISCC%" /Qp %VERARG% installer.iss
if errorlevel 1 goto :iscc_fail
echo.
echo ===== DONE: the installer is in the installer folder =====
if not defined CI explorer "%~dp0installer"
goto :end

:no_inno
echo [ERROR] Inno Setup is not installed. Install it with:  winget install JRSoftware.InnoSetup.7
echo or download it from https://jrsoftware.org/isdl.php  then run this file again.
goto :fail
:miss_iss
echo [ERROR] installer.iss not found. It must be in the SAME folder.
goto :fail
:miss_icon
echo [ERROR] app.ico not found. Copy app.ico or make_icon.py into this folder.
goto :fail
:iscc_fail
echo [ERROR] Inno Setup failed. See the message above.
goto :fail
:fail
set "RC=1"
echo.
echo ===== INSTALLER BUILD FAILED =====
:end
echo.
if not defined CI pause
endlocal & exit /b %RC%
