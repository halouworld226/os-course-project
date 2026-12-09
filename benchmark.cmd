@echo off
cd /d "%~dp0"
set "PYTHON=.venv\Scripts\python.exe"
if not exist "%PYTHON%" set "PYTHON=python"
set "COMPILER=.local-deployment\llvm-mingw-20241217-ucrt-x86_64\bin\x86_64-w64-mingw32-g++.exe"
if not exist "%COMPILER%" set "COMPILER=g++"
"%PYTHON%" build.py --compiler "%COMPILER%" --output build\benchmark
if errorlevel 1 pause & exit /b 1
"%PYTHON%" tools\worker_benchmark.py
if errorlevel 1 pause
