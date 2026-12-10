@echo off
setlocal EnableDelayedExpansion
rem Start the SEO dashboard on Windows: http://127.0.0.1:8765/
cd /d "%~dp0"
chcp 65001 >nul

set "VENV_PY=%~dp0.venv\Scripts\python.exe"
if exist "%VENV_PY%" goto deps

rem ---- find Python 3.11+ ----
set "PY="
for %%C in ("py -3" "python" "python3") do (
  if not defined PY (
    %%~C -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>&1 && set "PY=%%~C"
  )
)
if not defined PY (
  for %%D in ("%LOCALAPPDATA%\Programs\Python" "%ProgramFiles%" "%USERPROFILE%\miniconda3" "%USERPROFILE%\anaconda3" "%USERPROFILE%\.conda" "%ProgramData%\miniconda3" "%ProgramData%\anaconda3") do (
    if not defined PY for /f "delims=" %%P in ('dir /b /s "%%~D\python.exe" 2^>nul') do (
      if not defined PY (
        echo %%P | findstr /i /c:"\Lib\" /c:"\pkgs\" /c:"\WindowsApps\" >nul || (
          "%%P" -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>&1 && set "PY="%%P""
        )
      )
    )
  )
)
if not defined PY (
  echo.
  echo Python 3.11+ not found.
  echo Install it, for example:  winget install Python.Python.3.12
  echo or from https://www.python.org/downloads/ ^(tick "Add python.exe to PATH"^),
  echo then run start.bat again.
  echo.
  pause
  exit /b 1
)
echo Using Python: %PY%
%PY% -m venv .venv
if not exist "%VENV_PY%" (
  echo Could not create the virtual environment in %~dp0.venv
  pause
  exit /b 1
)

:deps
rem Reinstall only when requirements.txt changed since the last successful install
if exist "%~dp0.venv\requirements.installed.txt" fc /b "%~dp0requirements.txt" "%~dp0.venv\requirements.installed.txt" >nul 2>&1 && goto run
rem Ignore every pip.ini (user, global, site) and index variables: they may point to unreachable mirrors
set "PIP_CONFIG_FILE=nul"
set "PIP_INDEX_URL="
set "PIP_EXTRA_INDEX_URL="
"%VENV_PY%" -m pip install --index-url https://pypi.org/simple -r requirements.txt
if errorlevel 1 (
  echo Installing dependencies from https://pypi.org failed. Check the internet connection, VPN or proxy,
  echo then run start.bat again.
  pause
  exit /b 1
)
copy /y "%~dp0requirements.txt" "%~dp0.venv\requirements.installed.txt" >nul

:run
"%VENV_PY%" -m seo_dashboard serve
pause
