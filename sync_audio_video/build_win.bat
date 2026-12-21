@echo off
REM build_win.bat
REM -------------
REM Builds the Stellar Theory Audio Video Sync Tool for Windows.
REM Run from the project root folder:
REM   build_win.bat
REM
REM Requirements:
REM   - Python 3.8+ on PATH (python.org)
REM   - ffmpeg on PATH (ffmpeg.org)
REM   - pip install pyinstaller librosa scipy soundfile numpy pillow

setlocal enabledelayedexpansion

echo ==================================================
echo   Stellar Theory Sync Tool -- Windows Build
echo ==================================================

REM ── Preflight checks ──────────────────────────────────────────────────────────

echo.
echo [1/5] Checking requirements...

python --version >nul 2>&1
if errorlevel 1 (
    echo ERROR: Python not found. Install from https://python.org and add to PATH.
    exit /b 1
)
python --version

python -c "import PyInstaller" >nul 2>&1
if errorlevel 1 (
    echo ERROR: PyInstaller not found. Run: pip install pyinstaller
    exit /b 1
)

where ffmpeg >nul 2>&1
if errorlevel 1 (
    echo ERROR: ffmpeg not found. Install from https://ffmpeg.org and add to PATH.
    exit /b 1
)
for /f "tokens=*" %%i in ('where ffmpeg') do echo   ffmpeg found at: %%i

where ffprobe >nul 2>&1
if errorlevel 1 (
    echo ERROR: ffprobe not found. It should be installed alongside ffmpeg.
    exit /b 1
)

for %%p in (librosa scipy soundfile numpy PIL) do (
    python -c "import %%p" >nul 2>&1
    if errorlevel 1 (
        echo ERROR: Python package missing: %%p
        echo Run: pip install librosa scipy soundfile numpy pillow
        exit /b 1
    )
)
echo   All requirements satisfied.

REM ── Clean previous builds ─────────────────────────────────────────────────────

echo.
echo [2/5] Cleaning previous build artifacts...
if exist build rmdir /s /q build
if exist dist  rmdir /s /q dist
echo   Done.

REM ── Run PyInstaller ───────────────────────────────────────────────────────────

echo.
echo [3/5] Running PyInstaller...
python -m PyInstaller stellar_sync_win.spec
if errorlevel 1 (
    echo ERROR: PyInstaller failed. See output above.
    exit /b 1
)
echo   PyInstaller finished.

if not exist "dist\StellarTheorySync" (
    echo ERROR: Output folder not found at dist\StellarTheorySync
    exit /b 1
)

REM ── Verify ffmpeg is bundled ──────────────────────────────────────────────────

echo.
echo [4/5] Verifying bundled ffmpeg...
if exist "dist\StellarTheorySync\ffmpeg.exe" (
    echo   ffmpeg bundled successfully.
) else if exist "dist\StellarTheorySync\_internal\ffmpeg.exe" (
    echo   ffmpeg bundled successfully in _internal.
) else (
    echo   WARNING: ffmpeg.exe not found in output folder.
)

REM ── Package as zip ────────────────────────────────────────────────────────────

echo.
echo [5/5] Creating zip archive...

set ZIP_NAME=StellarTheorySync-1.0.0-windows.zip

REM Use PowerShell to create the zip (available on Windows 10+)
powershell -Command "Compress-Archive -Path 'dist\StellarTheorySync\*' -DestinationPath '%ZIP_NAME%' -Force"
if errorlevel 1 (
    echo ERROR: Failed to create zip archive.
    exit /b 1
)
echo   Zip created: %ZIP_NAME%

REM ── Summary ───────────────────────────────────────────────────────────────────

echo.
echo ==================================================
echo   Build complete!
echo ==================================================
echo.
echo   Executable : dist\StellarTheorySync\StellarTheorySync.exe
echo   Zip        : %ZIP_NAME%
echo.
echo   To test: double-click dist\StellarTheorySync\StellarTheorySync.exe
echo.
