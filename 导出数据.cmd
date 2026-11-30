@echo off
setlocal
chcp 65001 >nul
set PYTHONUTF8=1
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Missing .venv\Scripts\python.exe
  pause
  exit /b 1
)
if "%~1"=="" (
  ".venv\Scripts\python.exe" -m workflow.export_published_tables --copy-current
) else if /i "%~1"=="--candidate" (
  ".venv\Scripts\python.exe" -m workflow.export_published_tables --candidate-workbook
) else if /i "%~1"=="--full" (
  call :full %*
) else (
  ".venv\Scripts\python.exe" -m workflow.export_data %*
)
set "result=%ERRORLEVEL%"
pause
exit /b %result%

:full
if /i "%~1"=="--full" shift
".venv\Scripts\python.exe" -m workflow.export_published_tables --workbook %1 %2 %3 %4 %5 %6 %7 %8 %9
exit /b %errorlevel%
