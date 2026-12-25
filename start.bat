@echo off
chcp 65001 >nul
cd /d %~dp0
if exist ".venv\Scripts\python.exe" (
  set PY=.venv\Scripts\python.exe
) else (
  set PY=python
)
echo Starting EcomGuard Demo at http://127.0.0.1:8000 ...
"%PY%" -m uvicorn app.main:app --reload --port 8000
