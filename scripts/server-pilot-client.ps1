# Öffnet einen zusätzlichen nativen Testclient, ohne die lokale Start-Datenquelle zu ändern.
$ErrorActionPreference='Stop'
$root=Split-Path -Parent $PSScriptRoot
$python=Join-Path $env:LOCALAPPDATA 'Python/pythoncore-3.15-64/pythonw.exe'
if (-not (Test-Path -LiteralPath $python)) {throw 'Python 3.15 (pythonw) fehlt.'}
try {
    $health=Invoke-RestMethod -Uri 'http://127.0.0.1:58080/api/v1/health' -TimeoutSec 3
    if ($health.status -ne 'ok') {throw 'Kein gesunder Pilotserver.'}
} catch {throw 'Demo zuerst mit scripts/server-pilot-demo.ps1 -Action Start starten.'}
# Ein Desktopclient benötigt niemals einen Datenbank-Admin- oder Runtime-DSN.
foreach ($key in @('SORTWARE_SERVER_DSN','SORTWARE_TEST_DSN','FELXISUITE_TEST_PG_DSN','SORTWARE_TEST_SECRET_FILE','SORTWARE_BOOTSTRAP_PASSWORD')) {
    Remove-Item -LiteralPath ('Env:'+$key) -ErrorAction SilentlyContinue
}
$main=Join-Path $root 'main.py'
Start-Process -FilePath $python -ArgumentList ('-B "{0}" --server http://127.0.0.1:58080' -f $main) -WorkingDirectory $root
