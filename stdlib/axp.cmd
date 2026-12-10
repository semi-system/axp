@echo off
setlocal
if /I "%~1"=="build" if /I "%~2"=="--single" (
  echo axp build --single currently supports Linux only 1>&2
  exit /b 2
)
if exist "%~dp0bin\axp-runner.exe" (
  "%~dp0bin\axp-runner.exe" "%~dp0lib\axpc.axbc" --root "%~dp0lib\stdlib" %*
) else (
set ARCH=x86_64
if /I "%PROCESSOR_ARCHITECTURE%"=="ARM64" set ARCH=arm64
"%~dp0..\build\windows-%ARCH%\axp-runner.exe" "%~dp0seed\axpc.axbc" --root "%~dp0." %*
)
