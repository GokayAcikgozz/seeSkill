@echo off
setlocal
set "PY="
for /d %%D in ("%LOCALAPPDATA%\Programs\Python\Python3*") do if exist "%%D\python.exe" set "PY=%%D\python.exe"
if not defined PY for /f "delims=" %%P in ('where python 2^>nul ^| findstr /v /i WindowsApps') do if not defined PY set "PY=%%P"
if not defined PY echo Python bulunamadi (Python 3.12 kurulmali). 1>&2
if defined PY "%PY%" -u "%~dp0sunucu.py"
