@echo off
setlocal
chcp 65001 >nul

for %%I in ("%~dp0..") do set "ROOT_DIR=%%~fI"

set "PYTHON_BIN=%CHAPTERFLOW_PYTHON%"
if not defined PYTHON_BIN if exist "%ROOT_DIR%\.conda\python.exe" set "PYTHON_BIN=%ROOT_DIR%\.conda\python.exe"
if not defined PYTHON_BIN if exist "%ROOT_DIR%\.venv\Scripts\python.exe" set "PYTHON_BIN=%ROOT_DIR%\.venv\Scripts\python.exe"
if not defined PYTHON_BIN set "PYTHON_BIN=python"

set "BACKEND_HOST=%CHAPTERFLOW_HOST%"
if not defined BACKEND_HOST set "BACKEND_HOST=127.0.0.1"

set "BACKEND_PORT=%CHAPTERFLOW_PORT%"
if not defined BACKEND_PORT set "BACKEND_PORT=8000"

set "FRONTEND_PORT=%CHAPTERFLOW_UI_PORT%"
if not defined FRONTEND_PORT set "FRONTEND_PORT=5173"

set "PYTHONPATH=%ROOT_DIR%;%PYTHONPATH%"

echo [ChapterFlow] Root: %ROOT_DIR%
echo [ChapterFlow] Python: %PYTHON_BIN%
echo [ChapterFlow] Starting backend gateway on http://%BACKEND_HOST%:%BACKEND_PORT% ...
start "ChapterFlow Backend" /D "%ROOT_DIR%" cmd /k ""%PYTHON_BIN%" -m uvicorn chapterflow.api.app:create_app --factory --host %BACKEND_HOST% --port %BACKEND_PORT%"

echo [ChapterFlow] Starting frontend dev server on http://127.0.0.1:%FRONTEND_PORT% ...
start "ChapterFlow UI" /D "%ROOT_DIR%" cmd /k "npm --prefix ui run dev -- --host 127.0.0.1 --port %FRONTEND_PORT%"

echo [ChapterFlow] Ready! Open http://127.0.0.1:%FRONTEND_PORT% (or http://%BACKEND_HOST%:%BACKEND_PORT% for built UI).
echo [ChapterFlow] Close the two spawned windows to stop backend and frontend.
endlocal
