@echo off
cd /d "%~dp0"
python -m pip install -r requirements.txt pyinstaller -q
python -m PyInstaller --noconfirm --clean --onefile --windowed --name DocumentToolkit ^
  --add-data "static;static" --collect-all rapidocr_onnxruntime --collect-all pdf2docx ^
  --hidden-import fitz --exclude-module tkinter --exclude-module matplotlib launcher.py
echo.
echo Built: dist\DocumentToolkit.exe
pause
