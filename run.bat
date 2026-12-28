@echo off
rem Starts Beacon at http://localhost:8000. Press Ctrl+C to stop it.
rem Works from any folder. Extra options go to uvicorn, for example: run --port 8001
setlocal
cd /d "%~dp0backend" || exit /b 1

rem Use the project's virtual environment if there is one, otherwise the py launcher.
set "PYTHON=py"
if exist "%~dp0venv\Scripts\python.exe" set "PYTHON=%~dp0venv\Scripts\python.exe"
if exist "%~dp0.venv\Scripts\python.exe" set "PYTHON=%~dp0.venv\Scripts\python.exe"

"%PYTHON%" -c "import fastapi, uvicorn" >nul 2>nul
if errorlevel 1 (
    echo Beacon's Python packages are not installed. Install them with:
    echo   %PYTHON% -m pip install -r "%~dp0backend\requirements.txt"
    exit /b 1
)

set "ENV_FILE="
if exist "%~dp0.env" set "ENV_FILE=--env-file ../.env"

"%PYTHON%" -m uvicorn main:app --reload %ENV_FILE% %*
