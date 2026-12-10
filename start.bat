@echo off
rem Start the SEO dashboard on Windows: http://127.0.0.1:8765/
cd /d %~dp0
if not exist .venv (
  python -m venv .venv
  .venv\Scripts\python -m pip install -r requirements.txt
)
.venv\Scripts\python -m seo_dashboard serve
pause
