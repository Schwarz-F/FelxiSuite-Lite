# Fiktiver lokaler Pilot, keine reale Datenmigration.
param([ValidateSet('Start','Status','Stop')][string]$Action='Start', [switch]$EnableInventoryPilot,
      [switch]$EnableInternalOrderPilot,[switch]$EnableFollowupDraftPilot,[switch]$EnableDocumentDesignPilot,[switch]$EnableConfirmationArchivePilot,[switch]$EnableConfirmationMailSendPilot,[switch]$EnableCentralInboxPilot,[switch]$EnableCentralInboxSeenPilot,[switch]$EnableCashFloatProfilesPilot,[switch]$EnableContractDraftsPilot,[switch]$EnablePersonalMasterPilot,[switch]$EnableTravelDraftsPilot,[switch]$EnableCashCartPreparePilot,[switch]$EnableMailAssociationsPilot,[switch]$EnableCashCartDraftPilot,[switch]$EnableCreditorInvoiceDraftsPilot,[switch]$EnableTravelProviderListsPilot,[switch]$EnableMailPublicPdfPilot,[switch]$EnableCashShortcutProfilesPilot,[switch]$EnableMailComposeDraftsPilot,[switch]$EnableMailComposeAttachmentsPilot,[switch]$EnableCashTenderPreviewPilot)
if ($EnableFollowupDraftPilot -and -not $EnableInternalOrderPilot) {
    throw 'Folgebelegentwürfe benötigen auch -EnableInternalOrderPilot.'
}
if ($EnableConfirmationArchivePilot -and -not ($EnableInternalOrderPilot -and $EnableFollowupDraftPilot -and $EnableDocumentDesignPilot)) {
    throw 'Bestätigungsarchiv benötigt die drei vorgelagerten Pilotschalter.'
}
if (($EnableConfirmationMailSendPilot -or $EnableCentralInboxPilot) -and -not $EnableConfirmationArchivePilot) {throw 'Mailversandpilot benötigt Archivpilot.'}
if ($EnableCentralInboxSeenPilot -and -not $EnableCentralInboxPilot){throw 'Lesestatuspilot benötigt -EnableCentralInboxPilot.'}
if ($EnableMailPublicPdfPilot -and -not $EnableCentralInboxPilot){throw 'Mail-PDF-Pilot benoetigt -EnableCentralInboxPilot.'}
if ($EnableMailComposeDraftsPilot -and -not $EnableConfirmationArchivePilot){throw 'Private Mailentwuerfe benoetigen die zentrale Absenderregistry.'}
if ($EnableMailComposeAttachmentsPilot -and -not $EnableMailComposeDraftsPilot){throw "Private Mailentwurfsanlagen erfordern den Entwurfspilot."}
if ($EnableCashTenderPreviewPilot -and -not $EnableCashCartDraftPilot){throw 'Zahlartenvorschau benoetigt den gespeicherten privaten Warenkorb.'}
$ErrorActionPreference='Stop'
$root=Split-Path -Parent $PSScriptRoot
$demo=Join-Path $env:LOCALAPPDATA 'FelxiSuite-DevTest'
$pidFile=Join-Path $demo 'pilot-api.pid'
$python=Join-Path $env:LOCALAPPDATA 'Python/pythoncore-3.15-64/python.exe'
$tool=Join-Path $root 'tools/server_pilot_demo.py'
if (-not (Test-Path -LiteralPath $python)) {throw 'Python 3.15 fehlt.'}
function KnownPilot {
    if (-not (Test-Path -LiteralPath $pidFile)) {return $null}
    $number=[int]([IO.File]::ReadAllText($pidFile).Trim())
    $process=Get-CimInstance Win32_Process -Filter "ProcessId=$number" -ErrorAction SilentlyContinue
    if ($process -and $process.ExecutablePath -eq $python -and $process.CommandLine -and
        $process.CommandLine.Contains($tool) -and $process.CommandLine.TrimEnd().EndsWith(' serve')) {return $process}
    return $null
}
$active=KnownPilot
if ($Action -eq 'Status') {
    if ($active) {Write-Host "Demo-API aktiv (PID $($active.ProcessId)), http://127.0.0.1:58080"}
    else {Write-Host 'Demo-API nicht aktiv.'}
    return
}
if ($Action -eq 'Stop') {
    if ($active) {Stop-Process -Id $active.ProcessId}
    if (Test-Path -LiteralPath $pidFile) {Remove-Item -LiteralPath $pidFile}
    Write-Host 'Demo-API gestoppt. PostgreSQL-Daten bleiben erhalten.'
    return
}
if ($active) {Write-Host 'Demo-API läuft bereits.'; return}
if (Get-NetTCPConnection -LocalPort 58080 -State Listen -ErrorAction SilentlyContinue) {
    throw 'Port 58080 ist belegt; fremde Prozesse bleiben unangetastet.'
}
# Explicitly restricted Docker dev fixture, never a production DSN.
& (Join-Path $PSScriptRoot 'server-devtest.ps1') -Action Up
. (Join-Path $PSScriptRoot 'server-devtest.ps1') -Action Env
$env:PYTHONPATH="$root;$demo\python-test-deps;$env:APPDATA\Python\Python315\site-packages"
$env:PYTHONDONTWRITEBYTECODE='1'
$env:SORTWARE_ENABLE_INVENTORY_PILOT=if($EnableInventoryPilot){'1'}else{'0'}
$env:SORTWARE_ENABLE_INTERNAL_ORDER_PILOT=if($EnableInternalOrderPilot){'1'}else{'0'}
$env:SORTWARE_ENABLE_FOLLOWUP_DRAFT_PILOT=if($EnableFollowupDraftPilot){'1'}else{'0'}
$env:SORTWARE_ENABLE_DOCUMENT_DESIGN_PILOT=if($EnableDocumentDesignPilot){'1'}else{'0'}
$env:SORTWARE_ENABLE_CONFIRMATION_ARCHIVE_PILOT=if($EnableConfirmationArchivePilot){'1'}else{'0'}
$env:SORTWARE_ENABLE_CONFIRMATION_MAIL_SEND_PILOT=if($EnableConfirmationMailSendPilot){'1'}else{'0'}
$env:SORTWARE_ENABLE_CENTRAL_INBOX_PILOT=if($EnableCentralInboxPilot){'1'}else{'0'}
$env:SORTWARE_ENABLE_CENTRAL_INBOX_SEEN_PILOT=if($EnableCentralInboxSeenPilot){'1'}else{'0'}
$env:SORTWARE_ENABLE_CASH_SHORTCUT_PROFILES_PILOT=if($EnableCashShortcutProfilesPilot){'1'}else{'0'}
$env:SORTWARE_ENABLE_CASH_FLOAT_PROFILES_PILOT=if($EnableCashFloatProfilesPilot){'1'}else{'0'}
$env:SORTWARE_ENABLE_CONTRACT_DRAFTS_PILOT=if($EnableContractDraftsPilot){'1'}else{'0'}
$env:SORTWARE_ENABLE_PERSONAL_MASTER_PILOT=if($EnablePersonalMasterPilot){'1'}else{'0'}
$env:SORTWARE_ENABLE_TRAVEL_DRAFTS_PILOT=if($EnableTravelDraftsPilot){'1'}else{'0'}
$env:SORTWARE_ENABLE_TRAVEL_PROVIDER_LISTS_PILOT=if($EnableTravelProviderListsPilot){'1'}else{'0'}
$env:SORTWARE_ENABLE_CREDITOR_INVOICE_DRAFTS_PILOT=if($EnableCreditorInvoiceDraftsPilot){'1'}else{'0'}
$env:SORTWARE_ENABLE_CASH_CART_PREPARE_PILOT=if($EnableCashCartPreparePilot){'1'}else{'0'}
$env:SORTWARE_ENABLE_CASH_TENDER_PREVIEW_PILOT=if($EnableCashTenderPreviewPilot){'1'}else{'0'}
$env:SORTWARE_ENABLE_CASH_CART_DRAFT_PILOT=if($EnableCashCartDraftPilot){'1'}else{'0'}
$env:SORTWARE_ENABLE_MAIL_ASSOCIATIONS_PILOT=if($EnableMailAssociationsPilot){'1'}else{'0'}
$env:SORTWARE_ENABLE_MAIL_PUBLIC_PDF_PILOT=if($EnableMailPublicPdfPilot){'1'}else{'0'}
$env:SORTWARE_ENABLE_MAIL_COMPOSE_DRAFTS_PILOT=if($EnableMailComposeDraftsPilot){'1'}else{'0'}
# Do not inherit mutation pilots or real sender permissions from the caller.
$env:SORTWARE_ENABLE_MAIL_COMPOSE_SEND_PILOT='0'
$env:SORTWARE_ENABLE_MAIL_COMPOSE_SEND_MULTI_PILOT='0'
$env:SORTWARE_ENABLE_PURCHASE_LINKED_RECEIPT_PILOT='0'
$env:SORTWARE_ENABLE_INVENTORY_COUNT_COMMIT_PILOT='0'
$env:SORTWARE_ENABLE_MAIL_COMPOSE_ATTACHMENTS_PILOT='0'
$env:SORTWARE_DEMO_MAIL_COMPOSE_ATTACHMENTS=if($EnableMailComposeAttachmentsPilot){'1'}else{'0'}
$env:SORTWARE_ENABLE_INVOICE_ISSUANCE_REHEARSAL_PILOT='0'
$env:SORTWARE_ENABLE_INVOICE_SETTLEMENT_REHEARSAL_PILOT='0'
$env:SORTWARE_ENABLE_TRAVEL_CLARIFICATION_PILOT='0'
$env:SORTWARE_ENABLE_CENTRAL_INBOX_MOVE_PILOT='0'
$env:SORTWARE_ENABLE_MAIL_COMPOSE_ATTACHMENT_REHEARSAL_PILOT='0'
$env:SORTWARE_ENABLE_MEMBERSHIP_ROLE_PREFLIGHT_PILOT='0'
$env:SORTWARE_ENABLE_MEMBERSHIP_ROLE_MUTATION_REHEARSAL_PILOT='0'
$env:SORTWARE_ENABLE_CASH_LIFECYCLE_REHEARSAL_PILOT='0'
$env:SORTWARE_ENABLE_MAIL_COMPOSE_ATTACHMENT_DISPATCH_PILOT='0'
Remove-Item Env:SORTWARE_IMAP_PROVIDERS_JSON -ErrorAction SilentlyContinue
Remove-Item Env:SORTWARE_IMAP_PROVIDERS_FILE -ErrorAction SilentlyContinue
Remove-Item Env:SORTWARE_MAIL_PROVIDERS_JSON -ErrorAction SilentlyContinue
Remove-Item Env:SORTWARE_MAIL_PROVIDERS_FILE -ErrorAction SilentlyContinue
& $python -X utf8 -B $tool setup
if ($LASTEXITCODE -ne 0) {throw 'Demo-Einrichtung fehlgeschlagen.'}
$runtimeSecret=Join-Path $demo 'pilot-runtime.secret'
$password=[IO.File]::ReadAllText($runtimeSecret).Trim()
if ($password -notmatch '^[0-9a-f]{64}$') {throw 'Demo-Laufzeitgeheimnis ungültig.'}
# API process must never receive the privileged bootstrap/test connection.
$env:SORTWARE_SERVER_DSN=('postgresql://sortware_demo_runtime:'+$password+'@127.0.0.1:55432/felxisuite_test')
Remove-Item Env:SORTWARE_TEST_DSN -ErrorAction SilentlyContinue
Remove-Item Env:FELXISUITE_TEST_PG_DSN -ErrorAction SilentlyContinue
Remove-Item Env:SORTWARE_TEST_SECRET_FILE -ErrorAction SilentlyContinue
foreach ($item in Get-ChildItem Env:) {
    if ($item.Name -match '^(SORTWARE_SUMUP_|SORTWARE_GITHUB_|SORTWARE_REISE_IMAP_|FELXISUITE_RELEASE_SIGNING_)') {
        Remove-Item -LiteralPath ("Env:"+$item.Name) -ErrorAction SilentlyContinue
    }
}

$stdout=Join-Path $demo 'pilot-api.stdout.log'
$stderr=Join-Path $demo 'pilot-api.stderr.log'
$process=Start-Process -FilePath $python -ArgumentList ('-X utf8 -B "{0}" serve' -f $tool) -WorkingDirectory $root -WindowStyle Hidden -RedirectStandardOutput $stdout -RedirectStandardError $stderr -PassThru
[IO.File]::WriteAllText($pidFile,[string]$process.Id)
$ready=$false
for ($i=0; $i -lt 30; $i++) {
    Start-Sleep -Milliseconds 400
    if ($process.HasExited) {break}
    try {
        $health=Invoke-RestMethod -Uri 'http://127.0.0.1:58080/api/v1/health' -TimeoutSec 2
        if ($health.status -eq 'ok') {$ready=$true;break}
    } catch {}
}
if (-not $ready) {throw 'Demo-API nicht gesund; lokale Logdatei prüfen.'}
Write-Host 'Demo-API gesund: http://127.0.0.1:58080'
Write-Host "Fiktive Zugangsdaten: $(Join-Path $demo 'pilot-zugaenge.txt')"
