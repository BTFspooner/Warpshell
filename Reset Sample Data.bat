@echo off
setlocal

set "HERE=%~dp0"
set "LIVE=%HERE%sample_warp_home"
set "SEED=%HERE%sample_warp_home_seed"

if not exist "%SEED%" (
  echo sample_warp_home_seed was not found.
  pause
  exit /b 1
)

echo This will reset sample profiles and saved sessions.
echo Any changes made inside sample_warp_home will be removed.
echo.
choice /c YN /m "Reset sample data"
if errorlevel 2 exit /b 0

if exist "%LIVE%" rmdir /s /q "%LIVE%"
xcopy "%SEED%" "%LIVE%" /e /i /y >nul

echo Sample data reset.
pause
