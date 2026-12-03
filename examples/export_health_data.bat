@echo off
setlocal DisableDelayedExpansion

echo Google Health daily export
echo Timezone: this machine's local timezone
echo.

set "EXPORT_DATE="
set /p "EXPORT_DATE=Date to export (YYYY-MM-DD, 0=today, -1=1 day ago): "
if not defined EXPORT_DATE goto :missing_date

set "OUTPUT_FOLDER="
set /p "OUTPUT_FOLDER=Output folder: "
if not defined OUTPUT_FOLDER goto :missing_folder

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

:missing_folder
echo Output folder is required.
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
