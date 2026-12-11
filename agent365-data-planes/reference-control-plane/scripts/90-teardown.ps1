# Tear-down: removes everything this repo created, to stop the cost. Asks before it deletes.
# Usage: .\90-teardown.ps1            (shows what will be removed and asks)
#        .\90-teardown.ps1 -Force     (no prompt)
param([switch]$Force)

. "$PSScriptRoot\lib.ps1"
Set-RcpSubscription

Write-Host "This will remove:"
Write-Host "  - the Entra diagnostic setting rcp-eval-entra-agent-identity"
Write-Host "  - the resource group $($RCP.ResourceGroup) and everything in it (Event Hubs, App Service, the PostgreSQL database and its data, any storage)"
Write-Host "  - the app registrations rcp-viewer-auth, rcp-broker-auth, rcp-core-auth and rcp-probe (if they exist)"
Write-Host "Not removed: any Conditional Access policy named RCP-Quarantine-* the broker created (delete it in Entra), incident tags it added, the Defender streaming setting (delete it in the Defender portal) and the Purview audit subscriptions (they cost nothing)."
if (-not $Force) {
    $answer = Read-Host "Type the resource group name to confirm"
    if ($answer -ne $RCP.ResourceGroup) { Write-Host 'Cancelled.'; return }
}

try {
    Invoke-Az rest --method DELETE --url 'https://management.azure.com/providers/microsoft.aadiam/diagnosticSettings/rcp-eval-entra-agent-identity?api-version=2017-04-01' -o none | Out-Null
    Write-Host 'Removed the Entra diagnostic setting.'
} catch { Write-Host "Diagnostic setting: $($_.Exception.Message)" }

foreach ($n in 'rcp-viewer-auth', 'rcp-broker-auth', 'rcp-core-auth', 'rcp-probe') {
    $ids = (Invoke-Az ad app list --display-name $n --query '[].id' -o tsv) -split "`n" | Where-Object { $_ }
    foreach ($id in $ids) { Invoke-Az ad app delete --id $id -o none | Out-Null; Write-Host "Removed app registration $n" }
}

Invoke-Az group delete -n $RCP.ResourceGroup --yes --no-wait -o none | Out-Null
Write-Host "Deleting resource group $($RCP.ResourceGroup) (runs in the background)."
Write-Host "Verify later with: az group exists -n $($RCP.ResourceGroup)   (expect false)"
if (Test-Path $RCP.ProbeSecretFile) { Write-Host "Delete the secret file yourself: $($RCP.ProbeSecretFile)" }
