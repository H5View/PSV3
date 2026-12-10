@echo off
setlocal
pushd "%~dp0" || exit /b 1
if not exist .venv\Scripts\python.exe (
    echo Run Setup-PhantomStrike.cmd first.
    popd
    exit /b 1
)
if not exist frontend\dist\index.html (
    echo The dashboard is unbuilt. Run Setup-PhantomStrike.cmd first.
    popd
    exit /b 1
)
if "%~1"=="" (
    start "Phantom Strike V3" "%~dp0.venv\Scripts\python.exe" -m phantom run
) else (
    ".venv\Scripts\python.exe" -m phantom run %*
)
set "phantom_exit=%errorlevel%"
popd
exit /b %phantom_exit%
