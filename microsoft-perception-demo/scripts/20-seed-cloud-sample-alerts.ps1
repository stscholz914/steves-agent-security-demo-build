# Fires Microsoft Defender for Cloud sample alerts, one bundle at a time, so the Defender portal has cloud incidents to triage.
# Needs Defender for Cloud plans on the subscription for the services you pick. The alerts are titled [SAMPLE ALERT].
# Note: Defender XDR may merge several sample alerts into one multi-stage incident. An agent investigation of such an incident
# is expected to say "sample telemetry" (see README, "What I found").
. "$PSScriptRoot\_common.ps1"
Set-PcpSubscription

$loc = $PCP.DefenderLocation
foreach ($bundle in $PCP.SampleAlertBundles) {
    $tmp = New-TemporaryFile
    Set-Content $tmp (@{ properties = @{ kind = 'Bundles'; bundles = @($bundle) } } | ConvertTo-Json -Compress) -Encoding ascii
    try {
        Invoke-Az rest --method POST `
            --url "https://management.azure.com/subscriptions/$($PCP.SubscriptionId)/providers/Microsoft.Security/locations/$loc/alerts/default/simulate?api-version=2022-01-01" `
            --headers 'Content-Type=application/json' --body "@$tmp" -o none | Out-Null
        Write-Host "  requested: $bundle"
    } catch { Write-Warning "  $bundle : $($_.Exception.Message)" } finally { Remove-Item $tmp -Force }
}
Write-Host "`nIncidents appear in the Defender portal within a few minutes."
