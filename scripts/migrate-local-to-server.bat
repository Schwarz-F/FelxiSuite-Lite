@echo off
setlocal DisableDelayedExpansion
if /i "%~1"=="--help" goto :usage
if /i "%~1"=="-h" goto :usage
if /i "%~1"=="/?" goto :usage
if not exist "%~dp0migrate-local-to-server.ps1" (
    echo Fehler: Die zugehoerige migrate-local-to-server.ps1 fehlt.
    echo Bitte die BAT im scripts-Ordner des Sortware-Projekts ausfuehren.
    if "%~1"=="" pause
    exit /b 2
)
set "PSEXE=powershell.exe"
where.exe pwsh.exe >nul 2>nul
if not errorlevel 1 set "PSEXE=pwsh.exe"
if "%~1"=="" goto :check
"%PSEXE%" -NoLogo -NoProfile -File "%~dp0migrate-local-to-server.ps1" %*
exit /b %errorlevel%
:check
echo Standard: Nur lokale Quelle pruefen. Kein Serverimport.
"%PSEXE%" -NoLogo -NoProfile -File "%~dp0migrate-local-to-server.ps1" -Mode Check
set "rc=%errorlevel%"
echo.
pause
exit /b %rc%
:usage
echo Sortware: Manuelle Migration
echo   %~nx0                          Nur pruefen (Standard, mit Pause)
echo   %~nx0 -Mode Import -LocalDocker -AllowPartial
echo   %~nx0 -Mode Verify -LocalDocker -Database NAME -Schema NAME
echo Weitere Optionen: -Profile PFAD -Report PFAD -IncludeEml -Schema NAME
echo Import erfordert manuelle Bestaetigungen. Keine Passwoerter in Argumenten.
exit /b 0
