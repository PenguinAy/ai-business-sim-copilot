@echo off
cd /d "%~dp0"
python launch_edge.py
if errorlevel 1 pause
