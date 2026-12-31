@echo off
rem Made with Open Code (AI) for the world
rem Screen2Text launcher (Windows) - finds Python and runs the tool.
setlocal
set "HERE=%~dp0"
where py >nul 2>&1
if %errorlevel%==0 (
    py -3 "%HERE%screen2text.py" %*
    exit /b %errorlevel%
)
where python >nul 2>&1
if %errorlevel%==0 (
    python "%HERE%screen2text.py" %*
    exit /b %errorlevel%
)
where python3 >nul 2>&1
if %errorlevel%==0 (
    python3 "%HERE%screen2text.py" %*
    exit /b %errorlevel%
)
echo Screen2Text needs Python 3: https://www.python.org/downloads/
echo (after installing, reopen the terminal and try again)
exit /b 2
