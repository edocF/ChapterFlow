@echo off
setlocal
set "taskPython=%CHAPTERFLOW_PYTHON%"
if not defined taskPython if exist "%~dp0.conda\python.exe" set "taskPython=%~dp0.conda\python.exe"
if not defined taskPython if exist "%~dp0.venv\Scripts\python.exe" set "taskPython=%~dp0.venv\Scripts\python.exe"
if not defined taskPython set "taskPython=python"
set "PYTHONPATH=%~dp0;%PYTHONPATH%"
"%taskPython%" -m chapterflow %*
exit /b %errorlevel%
