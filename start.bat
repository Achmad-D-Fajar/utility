@echo off
setlocal
cd /d "%~dp0"
if not defined DOTNET_ROOT if exist "%LOCALAPPDATA%\Microsoft\dotnet\dotnet.exe" set "DOTNET_ROOT=%LOCALAPPDATA%\Microsoft\dotnet"
set "EXE=%~dp0src\Utility\bin\Release\net8.0-windows10.0.19041.0\Utility.exe"
if exist "%EXE%" (
    start "" "%EXE%" %*
) else (
    echo Utility.exe not found. Build Utility.sln in Release mode first.
    pause
)
