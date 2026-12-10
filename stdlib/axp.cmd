@echo off
setlocal
if exist "%~dp0bin\axp-runner.exe" (
  "%~dp0bin\axp-runner.exe" "%~dp0lib\axpc.axbc" --root "%~dp0lib\stdlib" %*
) else (
set ARCH=x86_64
if /I "%PROCESSOR_ARCHITECTURE%"=="ARM64" set ARCH=arm64
"%~dp0..\build\windows-%ARCH%\axp-runner.exe" "%~dp0seed\axpc.axbc" --root "%~dp0." %*
)
