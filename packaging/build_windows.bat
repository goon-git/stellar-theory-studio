@echo off
rem Build the "Stellar Theory Studio" folder and a zip of it, ready for a GitHub release.
rem Usage (from anywhere):  packaging\build_windows.bat [version]
rem Needs: Python 3.12+ with the packages in packaging\requirements.txt (pip install -r ...).
setlocal
cd /d "%~dp0.."
set "VERSION=%~1"
if "%VERSION%"=="" set "VERSION=0.0.0-dev"
if "%VERSION:~0,1%"=="v" set "VERSION=%VERSION:~1%"

python packaging\make_icons.py || exit /b 1
set "STUDIO_VERSION=%VERSION%"
python -m PyInstaller --noconfirm --clean --distpath packaging\dist --workpath packaging\build\pyinstaller packaging\stellar_studio.spec || exit /b 1

set "ZIP=packaging\dist\StellarTheoryStudio-v%VERSION%-windows.zip"
if exist "%ZIP%" del "%ZIP%"
powershell -NoProfile -Command "Compress-Archive -Path 'packaging\dist\Stellar Theory Studio' -DestinationPath '%ZIP%'" || exit /b 1
echo Built %ZIP%
