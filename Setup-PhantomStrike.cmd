@echo off
setlocal
pushd "%~dp0" || exit /b 1
where python >nul 2>&1 || goto missing_python
where npm.cmd >nul 2>&1 || goto missing_node
python -c "import sys; sys.exit(sys.version_info < (3, 13))" || goto missing_python
node -e "const [major,minor]=process.versions.node.split('.').map(Number);process.exit(major<22||(major===22&&minor<12)?1:0)" || goto missing_node
if not exist ".venv\Scripts\pip.exe" (
    python -m venv .venv || goto failed
)
".venv\Scripts\python.exe" -m pip install -r requirements-dev.txt || goto failed
call npm.cmd --prefix frontend ci || goto failed
call npm.cmd --prefix frontend run build || goto failed
if not exist .env copy .env.example .env >nul
".venv\Scripts\python.exe" -m phantom migrate || goto failed
echo Setup complete. Run Start-PhantomStrike.cmd to start the engine and dashboard.
popd
exit /b 0

:missing_python
echo Python 3.13 is required on PATH.
goto failed

:missing_node
echo Node.js 22.12 or later is required on PATH.

:failed
echo Setup stopped. Review the command output above.
popd
exit /b 1

