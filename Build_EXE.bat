@echo off
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe py -3 -m venv .venv
if errorlevel 1 goto fail
.venv\Scripts\python.exe -m pip install -r requirements.txt pyinstaller
if errorlevel 1 goto fail
.venv\Scripts\python.exe -m PyInstaller --noconfirm --clean --onefile --collect-all imageio_ffmpeg --windowed --name VideoDuplicates video_duplicates.py
if errorlevel 1 goto fail
echo Done: dist\VideoDuplicates.exe
pause
exit /b 0
:fail
echo Build failed. Python 3.11 or 3.12 recommended.
pause
exit /b 1
