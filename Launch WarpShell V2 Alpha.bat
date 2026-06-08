@echo off
setlocal

set "WARPSHELL_PACKAGE=%~dp0"
set "WARPSHELL_HOME=%~dp0sample_warp_home"
set "WARPSHELL_SEED=%~dp0sample_warp_home_seed"
set "PYTHONUTF8=1"

if not exist "%WARPSHELL_SEED%" (
  echo sample_warp_home_seed was not found.
  pause
  exit /b 1
)

if not exist "%WARPSHELL_HOME%" (
  xcopy "%WARPSHELL_SEED%" "%WARPSHELL_HOME%" /e /i /y >nul
)

if not exist "%WARPSHELL_HOME%\sessions" mkdir "%WARPSHELL_HOME%\sessions"
if not exist "%WARPSHELL_HOME%\deleted" mkdir "%WARPSHELL_HOME%\deleted"

where python >nul 2>nul
if %errorlevel%==0 (
  python "%~dp0warpshell\warp_gui.py"
) else (
  py -3 "%~dp0warpshell\warp_gui.py"
)

if errorlevel 1 (
  echo.
  echo WarpShell failed to start. Make sure Python 3.11 or newer is installed.
  pause
)
