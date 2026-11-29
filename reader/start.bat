@echo off
rem Starts Markdown Reader on http://localhost:8765 and opens it in the browser.
rem Sending straight to Kindle / Google Drive needs this address; a page opened as a file cannot sign in to Google.
cd /d "%~dp0"
python serve.py
if errorlevel 1 pause
