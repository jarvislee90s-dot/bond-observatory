@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
set PYTHONUTF8=1
set "target=%~1"
set "selector=--current-pages"
if /i "%target%"=="--candidate" (
    set "target="
    set "selector=--candidate-pages"
)
if not defined target for /f "usebackq delims=" %%P in (`".venv\Scripts\python.exe" -m workflow.export_published_tables %selector%`) do set "target=%%P"
if not defined target (
    echo No verified release is available. See the preceding message.
    pause
    exit /b 1
)
if not exist "%target%\index.html" (
    echo Missing %target%\index.html. Build the site first. See README.md.
    pause
    exit /b 1
)
set "WRANGLER_SEND_METRICS=false"
echo Local dashboard: http://127.0.0.1:8788/
echo Package: %target%
echo When Wrangler is ready, press B to open the browser.
echo Press Ctrl+C in this window to stop the local dashboard.
call npx.cmd --yes wrangler@4.160.1 pages dev "%target%" --ip 127.0.0.1 --port 8788
set "result=%errorlevel%"
if not "%result%"=="0" pause
exit /b %result%
