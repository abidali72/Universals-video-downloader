@echo off
rem ============================================================
rem  Universal Video Downloader - one-click launcher
rem  Usage: double-click or run:  run_app.bat
rem  - reuses an already-running server on :8000 (no duplicates)
rem  - otherwise starts one and opens the browser the moment it's live
rem ============================================================
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo [ERROR] Virtual environment not found.
    echo         Run:  python -m venv .venv
    echo         Then: .venv\Scripts\pip install -r requirements.txt
    pause
    exit /b 1
)

rem --- Reuse a server that is already live (avoids stale/duplicate servers) ---
powershell -NoProfile -Command "try { $r = Invoke-WebRequest -UseBasicParsing -Uri 'http://127.0.0.1:8000/health' -TimeoutSec 2; if ($r.StatusCode -eq 200) { exit 0 } } catch {} ; exit 1" >nul 2>&1
if not errorlevel 1 (
    echo [OK] Server already running on port 8000 - opening browser.
    start "" "http://localhost:8000"
    exit /b 0
)

rem --- Start the server in its own window (visible logs, Ctrl+C to stop) ---
echo [OK] Starting server...
start "UVD API Server" cmd /k ".venv\Scripts\python.exe -m src.api.server"

rem --- Wait until /health responds, then open the browser (no manual delay) ---
set /a tries=0
:wait
set /a tries+=1
if %tries% gtr 30 (
    echo [WARN] Server did not become ready in 30s. Check the server window for errors.
    exit /b 0
)
powershell -NoProfile -Command "try { $r = Invoke-WebRequest -UseBasicParsing -Uri 'http://127.0.0.1:8000/health' -TimeoutSec 1; if ($r.StatusCode -eq 200) { exit 0 } } catch {} ; exit 1" >nul 2>&1
if errorlevel 1 (
    timeout /t 1 /nobreak >nul
    goto wait
)
echo [OK] Server is live at http://localhost:8000 - opening browser.
start "" "http://localhost:8000"
exit /b 0