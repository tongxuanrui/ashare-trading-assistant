@echo off
setlocal EnableExtensions DisableDelayedExpansion
pushd "%~dp0" || exit /b 1
if not exist "ashare_assistant\__main__.py" goto missing
if not exist "examples\signals.csv" goto missing
if not exist "examples\receipts.csv" goto missing

rem Use an installed interpreter only, including when the Python launcher is configured to install on demand.
set "PYTHON_MANAGER_AUTOMATIC_INSTALL=false"
set "PYLAUNCHER_ALLOW_INSTALL="
set "PYLAUNCHER_ALWAYS_INSTALL="
set "PYLAUNCHER_DRYRUN="
set "runner=py -3"
py -3 -E -S -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>&1 && goto ready
set "runner=python"
python -E -S -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>&1 && goto ready
set "runner=python3"
python3 -E -S -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>&1 && goto ready
echo Install Python 3.11 or later, then reopen start-demo.cmd.
goto failed

:ready
%runner% -E -S -B -X utf8 -m ashare_assistant demo --review-only --html var/sample-review.html
if not "%errorlevel%"=="0" goto report_failed
if not exist "var\sample-review.html" goto report_failed
if /i "%~1"=="--no-browser" goto done
start "" "var\sample-review.html" || goto open_failed
:done
popd
exit /b 0

:missing
echo Extract the entire ZIP, including both CSV files in examples, then try again.
goto failed

:report_failed
echo Could not create the sample report. Check the examples and write access to var.
goto failed

:open_failed
echo Open var\sample-review.html in your browser.
:failed
popd
if /i not "%~1"=="--no-browser" pause
exit /b 1
