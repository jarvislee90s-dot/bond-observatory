@echo off
setlocal
chcp 65001 >nul
set PYTHONUTF8=1
cd /d "%~dp0"
if "%~1"=="" (
    .venv\Scripts\python.exe -m workflow.workbook_output all --batch ".work/代码取数"
) else (
    .venv\Scripts\python.exe -m workflow.workbook_output --batch ".work/代码取数" %*
)
set "result=%errorlevel%"
pause
exit /b %result%
