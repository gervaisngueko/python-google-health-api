@echo off
setlocal DisableDelayedExpansion

echo Google Health daily export
echo Timezone: this machine's local timezone
echo.

set "EXPORT_DATE="
set /p "EXPORT_DATE=Date to export (YYYY-MM-DD, 0=today, -1=1 day ago): "
if not defined EXPORT_DATE goto :missing_date

set "DEFAULT_OUTPUT_FOLDER=%CD%\output"
set "OUTPUT_FOLDER="
set /p "OUTPUT_FOLDER=Output folder [%DEFAULT_OUTPUT_FOLDER%]: "
if not defined OUTPUT_FOLDER set "OUTPUT_FOLDER=%DEFAULT_OUTPUT_FOLDER%"
if exist "%OUTPUT_FOLDER%\." goto :output_ready
mkdir "%OUTPUT_FOLDER%"
if errorlevel 1 goto :output_error

:output_ready
set "TOKEN_FILE="
set /p "TOKEN_FILE=Token JSON path (Enter uses the configured default): "
if not defined TOKEN_FILE set "TOKEN_FILE=C:\Users\gmngu\Documents\aFitness\Beddit\current\scripts\oauth\token.json"

py -3.15 "%~dp0export_health_data.py" --date "%EXPORT_DATE%" --output-folder "%OUTPUT_FOLDER%" --token-file "%TOKEN_FILE%"
set "RESULT=%ERRORLEVEL%"
goto :finish

:missing_date
echo Date is required.
set "RESULT=2"
goto :finish

:output_error
echo Could not create the output folder. Check the path and permissions.
set "RESULT=2"
goto :finish

:finish
echo.
if "%RESULT%"=="0" (
    echo Export completed successfully.
) else (
    echo Export failed with exit code %RESULT%.
)
echo.
pause
exit /b %RESULT%
