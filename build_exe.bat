@echo off
setlocal EnableExtensions
set "RC=0"
cd /d "%~dp0"
title Ultimate Library Plus - Build EXE

echo ==================================================
echo   Ultimate Library Plus - packaging UltimateLibraryPlus (folder mode, fast startup)
echo ==================================================
echo Folder: %cd%
echo.

rem ---------- 1. check source files ----------
if not exist "KeyPrefix.py" goto :miss_main
if not exist "kp_core.py" goto :miss_core
if not exist "kp_tag.py" goto :miss_tag
if not exist "kp_wave.py" goto :miss_wave
if not exist "kp_theme.py" goto :miss_theme
if not exist "kp_audio.py" goto :miss_audio

rem ---------- 2. find Python ----------
set "PY="
where py >nul 2>&1
if not errorlevel 1 set "PY=py -3"
if not defined PY (
    where python >nul 2>&1
    if not errorlevel 1 set "PY=python"
)
if not defined PY goto :no_python
echo Using Python:
%PY% --version
if errorlevel 1 goto :no_python
echo.

rem ---------- 3. install libraries ----------
echo [1/5] Installing libraries (PyQt6, numpy, ffmpeg, Pillow, mutagen, PyInstaller)...
%PY% -m pip install --upgrade pip
%PY% -m pip install --upgrade pyinstaller mutagen pillow PyQt6 numpy imageio-ffmpeg
if errorlevel 1 goto :pip_fail
echo.

rem ---------- 4. pre-build checks ----------
echo [2/5] Checking libraries, icon and source code...
%PY% -c "import PyQt6.QtWidgets, PyQt6.QtMultimedia, numpy, imageio_ffmpeg, mutagen, PIL; imageio_ffmpeg.get_ffmpeg_exe(); print('Libraries OK')"
if errorlevel 1 goto :import_fail
%PY% -m py_compile KeyPrefix.py kp_core.py kp_tag.py kp_wave.py kp_theme.py kp_audio.py
if errorlevel 1 goto :compile_fail
if not exist "app.ico" (
    if exist "make_icon.py" %PY% make_icon.py
)
set "ICON="
if exist "app.ico" (
    set "ICON=--icon app.ico --add-data "app.ico;.""
) else (
    echo [WARNING] app.ico not found, the exe will use the default icon.
)
rem bundle the Visual C++ runtime DLLs so other PCs need nothing installed
set "EXTRA="
for %%D in (vcruntime140.dll vcruntime140_1.dll msvcp140.dll msvcp140_1.dll msvcp140_2.dll) do call :addbin %%D
echo.

rem ---------- 5. clean previous build ----------
echo [3/5] Cleaning previous build...
if exist "build" rmdir /s /q "build"
if exist "dist\UltimateLibraryPlus.exe" del /q "dist\UltimateLibraryPlus.exe"
if exist "dist\UltimateLibraryPlus" rmdir /s /q "dist\UltimateLibraryPlus"
if exist "dist\UltimateLibraryPlus" goto :locked
if exist "UltimateLibraryPlus.exe" del /q "UltimateLibraryPlus.exe"
echo.

rem ---------- 6. build ----------
echo [4/5] Building, this takes 1-3 minutes...
%PY% -m PyInstaller --noconfirm --clean --onedir --windowed --noupx --name UltimateLibraryPlus %ICON% %EXTRA% ^
 --hidden-import PIL.JpegImagePlugin --hidden-import PIL.PngImagePlugin ^
 --collect-all imageio_ffmpeg ^
 --hidden-import PIL.WebPImagePlugin --hidden-import PIL.BmpImagePlugin ^
 --exclude-module tkinter --exclude-module pandas ^
 --exclude-module matplotlib --exclude-module scipy ^
 --exclude-module PyQt6.QtQml --exclude-module PyQt6.QtQuick ^
 --exclude-module PyQt6.QtPdf --exclude-module PyQt6.QtSql --exclude-module PyQt6.QtTest ^
 --exclude-module PyQt6.QtBluetooth ^
 KeyPrefix.py
if errorlevel 1 goto :build_fail
set "TARGET=%~dp0dist\UltimateLibraryPlus\UltimateLibraryPlus.exe"
set "WD=%~dp0dist\UltimateLibraryPlus"
set "LNK=%~dp0Ultimate Library Plus.lnk"
if not exist "%TARGET%" goto :no_exe

echo.
echo [5/5] Testing the built exe (selftest)...
start /wait "" "%TARGET%" --selftest
if errorlevel 1 goto :selftest_fail
echo Selftest OK.

powershell -NoProfile -Command "$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:LNK); $s.TargetPath=$env:TARGET; $s.WorkingDirectory=$env:WD; $s.Save()"
echo.
echo ==================================================
echo   SUCCESS!
echo   Exe:      %TARGET%
echo   Shortcut: %LNK%
echo   To move to another PC, copy the WHOLE folder dist\UltimateLibraryPlus
echo ==================================================
if not defined NOPAUSE explorer /select,"%TARGET%"
goto :end

:miss_main
echo [ERROR] KeyPrefix.py not found in this folder.
goto :fail
:miss_core
echo [ERROR] kp_core.py not found. It must be in the SAME folder as this bat file.
goto :fail
:miss_tag
echo [ERROR] kp_tag.py not found. It must be in the SAME folder as this bat file.
goto :fail
:miss_wave
echo [ERROR] kp_wave.py not found. It must be in the SAME folder as this bat file.
goto :fail
:miss_theme
echo [ERROR] kp_theme.py not found. It must be in the SAME folder as this bat file.
goto :fail
:miss_audio
echo [ERROR] kp_audio.py not found. It must be in the SAME folder as this bat file.
goto :fail
:no_python
echo [ERROR] Python not found. Install Python 3.9+ from python.org and tick "Add python.exe to PATH".
goto :fail
:pip_fail
echo [ERROR] Library installation failed. Check your network connection and run again.
goto :fail
:import_fail
echo [ERROR] Could not import the libraries. See the error above.
goto :fail
:compile_fail
echo [ERROR] Syntax error in the source code. See the error above.
goto :fail
:selftest_fail
echo [ERROR] The exe was built but its selftest failed (missing library or UI error).
echo Details: %APPDATA%\UltimateLibraryPlus\selftest.log
goto :fail
:build_fail
echo [ERROR] PyInstaller failed. See the message above.
goto :fail
:locked
echo [ERROR] Cannot delete dist\UltimateLibraryPlus. Close the running app and try again.
goto :fail
:no_exe
echo [ERROR] Build finished but cannot find dist\UltimateLibraryPlus\UltimateLibraryPlus.exe.
echo Windows Defender may have removed it. Restore it from Windows Security - Protection history,
echo then add this folder to Exclusions.
goto :fail

:fail
set "RC=1"
echo.
echo ===== BUILD FAILED =====
:end
echo.
if not defined NOPAUSE pause
endlocal & exit /b %RC%

:addbin
if exist "%SystemRoot%\System32\%1" set "EXTRA=%EXTRA% --add-binary "%SystemRoot%\System32\%1;.""
exit /b
