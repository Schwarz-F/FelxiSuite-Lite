# Nur durch den Anwender bewusst ausfuehren. Keine automatische Migration.
param(
    [ValidateSet('Check','Import','Verify')][string]$Mode='Check',
    [string]$Profile,
    [string]$Schema,
    [switch]$AllowPartial,
    [switch]$IncludeEml,
    [switch]$LocalDocker,
    [string]$Database,
    [string]$Report
)
$ErrorActionPreference='Stop'
$root=Split-Path -Parent $PSScriptRoot
$python=Join-Path $env:LOCALAPPDATA 'Python/pythoncore-3.15-64/python.exe'
if(-not (Test-Path -LiteralPath $python)) {
    $cmd=Get-Command python.exe -ErrorAction SilentlyContinue
    if(-not $cmd){throw 'Python nicht gefunden.'}
    $python=$cmd.Source
}
if($LocalDocker -and $Mode -eq 'Check'){throw 'Check ist ohne Serverzugriff.'}
if($Database -and -not ($LocalDocker -and $Mode -eq 'Verify')){throw 'Database nur fuer die lesende LocalDocker-Zielpruefung.'}
if($LocalDocker -and $Mode -eq 'Verify' -and $Database -notmatch '^sortware_migration_[0-9a-f]{32}$'){throw 'Exakten erzeugten Datenbanknamen fuer Verify angeben.'}
$envKeys=@('PYTHONPATH','SORTWARE_MIGRATION_DSN','SORTWARE_SERVER_DSN','SORTWARE_TEST_DSN','FELXISUITE_TEST_PG_DSN','SORTWARE_TEST_SECRET_FILE','FELXI_TEST_NO_EXTERNAL','PYTHON_KEYRING_BACKEND')
$oldEnv=@{}
foreach($key in $envKeys){$oldEnv[$key]=[Environment]::GetEnvironmentVariable($key,'Process')}
$oldPythonPath=$env:PYTHONPATH
$deps=Join-Path $env:LOCALAPPDATA 'FelxiSuite-DevTest/python-test-deps'
$env:PYTHONPATH=($root+';'+$deps+';'+$oldPythonPath)
$argvList=@('-X','utf8','-B','-m','server.manual_migration')
if($Mode -eq 'Import'){$argvList+='--execute'}
if($Mode -eq 'Verify'){$argvList+='--verify-target'}
if($LocalDocker -and $Mode -eq 'Import'){$argvList+='--local-docker'}
if($Profile){$argvList+=@('--source',$Profile)}
if($Schema){$argvList+=@('--schema',$Schema)}
if($AllowPartial){$argvList+='--allow-partial'}
if($IncludeEml){$argvList+='--include-eml'}
if($Report){$argvList+=@('--report',$Report)}
Push-Location -LiteralPath $root
try {
    if($LocalDocker){
        & (Join-Path $PSScriptRoot 'server-devtest.ps1') -Action Env
        if($Mode -eq 'Verify'){
            if($env:SORTWARE_SERVER_DSN -notmatch '/felxisuite_test$'){throw 'Unerwartete Docker-Datenbankkonfiguration.'}
            $env:SORTWARE_MIGRATION_DSN=($env:SORTWARE_SERVER_DSN -replace '/felxisuite_test$',('/'+$Database))
        }else{
            Write-Host 'Bewusst gewaehlter lokaler Docker-Cluster: neue dedizierte Datenbank erst nach manueller Bestaetigung; bestehende Demo/Test-Datenbank bleibt ohne Profilimport.'
            $env:SORTWARE_MIGRATION_DSN=$env:SORTWARE_SERVER_DSN
        }
    }
    # Keep only the explicitly provided migration login, not runtime/test DSNs.
    foreach($key in @('SORTWARE_SERVER_DSN','SORTWARE_TEST_DSN','FELXISUITE_TEST_PG_DSN','SORTWARE_TEST_SECRET_FILE')){
        [Environment]::SetEnvironmentVariable($key,$null,'Process')
    }
    $env:PYTHON_KEYRING_BACKEND='keyring.backends.null.Keyring'
    & $python @argvList
    $code=$LASTEXITCODE
} finally {
    Pop-Location
    foreach($key in $envKeys){[Environment]::SetEnvironmentVariable($key,$oldEnv[$key],'Process')}
}
if($code -ne 0){Write-Warning "Migrationsskript beendet: Status $code (Details oben beachten)."}
exit $code
