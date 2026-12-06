@echo off
setlocal EnableExtensions EnableDelayedExpansion
cd /d "%~dp0"

where py >nul 2>&1
if not errorlevel 1 (
    py -3 -c "import sys" >nul 2>&1
    if not errorlevel 1 (
        py -3 setup_wizard.py %*
        set "result=!errorlevel!"
        if not "!result!"=="0" pause
        exit /b !result!
    )
)

where python >nul 2>&1
if not errorlevel 1 (
    python -c "import sys" >nul 2>&1
    if not errorlevel 1 (
        python setup_wizard.py %*
        set "result=!errorlevel!"
        if not "!result!"=="0" pause
        exit /b !result!
    )
)

echo ERROR: Python 3.11 or newer is required to run the setup wizard.
echo Install Python from https://www.python.org/downloads/windows/
echo During installation, enable the option to add Python to PATH.
pause
exit /b 1
