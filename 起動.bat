@echo off
cd /d "%~dp0"
set PY=%USERPROFILE%\Anaconda3\pythonw.exe
if not exist "%PY%" set PY=pythonw.exe
start "" "%PY%" -W ignore glass_map.py
