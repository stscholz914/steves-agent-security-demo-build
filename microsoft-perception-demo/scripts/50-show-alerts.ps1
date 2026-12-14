# Read-only. Lists recent Defender for Endpoint alerts and the incident each belongs to, and the device's recent response actions.
# Use it to find the REAL incident number to investigate: new alerts usually join an existing incident on the same device,
# not a new one.
param([int]$Hours = 3)
. "$PSScriptRoot\_common.ps1"
Set-PcpSubscription

$h = @{ Authorization = "Bearer $(Get-DefenderApiToken)" }
$since = (Get-Date).ToUniversalTime().AddHours(-$Hours).ToString('o')
$alerts = (Invoke-RestMethod -Headers $h -Uri "https://api.securitycenter.microsoft.com/api/alerts?`$filter=alertCreationTime ge $since&`$top=100").value
$vm = $PCP.VmName.ToLower()

Write-Host "== Alerts on $vm in the last $Hours h, by incident =="
$alerts | Where-Object { $_.computerDnsName -like "$vm*" } | Group-Object incidentId | ForEach-Object {
    '{0,-12} incident {1}: {2} alerts' -f '', $_.Name, $_.Count
    $_.Group | Sort-Object alertCreationTime | Select-Object -First 6 | ForEach-Object { '    {0:HH:mm:ss}  {1,-13} {2}' -f $_.alertCreationTime, $_.severity, $_.title }
}

Write-Host "`n== Response actions on the device (attack disruption shows here) =="
$m = (Invoke-RestMethod -Headers $h -Uri "https://api.securitycenter.microsoft.com/api/machines?`$filter=startswith(computerDnsName,'$vm')").value[0]
(Invoke-RestMethod -Headers $h -Uri "https://api.securitycenter.microsoft.com/api/machineactions?`$filter=machineId eq '$($m.id)'&`$top=5").value |
    ForEach-Object { '{0}  {1,-10} {2,-10} {3}' -f $_.creationDateTimeUtc, $_.type, $_.status, $_.requestor }
