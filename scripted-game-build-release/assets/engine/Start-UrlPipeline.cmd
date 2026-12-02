@echo off
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Start-UrlPipeline.ps1" %*
set "pipelineExit=%ERRORLEVEL%"
echo.
echo Pipeline exit code: %pipelineExit%
pause
exit /b %pipelineExit%
