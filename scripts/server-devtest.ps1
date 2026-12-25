# Nur lokale fiktive Serverintegrationstests. Kein Produktionsprofil.
param([ValidateSet('Up','Env','Status','Stop')][string]$Action='Up')
$ErrorActionPreference='Stop'
$root=Split-Path -Parent $PSScriptRoot
$secretDir=Join-Path $env:LOCALAPPDATA 'FelxiSuite-DevTest'
$secret=Join-Path $secretDir 'postgres.secret'
if ($Action -eq 'Up') {
    if (-not (Test-Path -LiteralPath $secret)) {
        New-Item -ItemType Directory -Path $secretDir -Force | Out-Null
        $bytes=New-Object byte[] 32
        $rng=[System.Security.Cryptography.RandomNumberGenerator]::Create()
        try {$rng.GetBytes($bytes)} finally {$rng.Dispose()}
        $password=[BitConverter]::ToString($bytes).Replace('-','').ToLowerInvariant()
        [IO.File]::WriteAllText($secret,$password,[Text.Encoding]::ASCII)
    }
}
if (-not (Test-Path -LiteralPath $secret)) {throw 'Testgeheimnis fehlt. Zuerst Up ausführen.'}
$password=[IO.File]::ReadAllText($secret).Trim()
if ($password -notmatch '^[0-9a-f]{64}$') {throw 'Ungültiges Testgeheimnis.'}
$env:SORTWARE_TEST_SECRET_FILE=$secret
$env:SORTWARE_SERVER_DSN="postgresql://felxisuite_test:${password}@127.0.0.1:55432/felxisuite_test"
$env:SORTWARE_TEST_DSN=$env:SORTWARE_SERVER_DSN
$env:FELXISUITE_TEST_PG_DSN=$env:SORTWARE_SERVER_DSN
$env:FELXI_TEST_NO_EXTERNAL='1'
$env:PYTHON_KEYRING_BACKEND='keyring.backends.null.Keyring'
if ($Action -eq 'Env') {return}
$docker=(Get-Command docker.exe -ErrorAction SilentlyContinue).Source
if (-not $docker) {$docker=Join-Path $env:ProgramFiles 'Docker/Docker/resources/bin/docker.exe'}
if (-not (Test-Path -LiteralPath $docker)) {throw 'Docker Desktop ist nicht installiert.'}
$env:PATH=(Split-Path -Parent $docker)+';'+$env:PATH
$compose=Join-Path $root 'server/compose.yaml'
switch ($Action) {
    'Up' { & $docker compose -f $compose up -d --wait postgres }
    'Stop' { & $docker compose -f $compose stop postgres }
    'Status' { & $docker compose -f $compose ps }
}
if ($LASTEXITCODE -ne 0) {throw "Docker Compose fehlgeschlagen: $LASTEXITCODE"}
