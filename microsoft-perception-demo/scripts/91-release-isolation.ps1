# Releases the demo VM from isolation if Defender attack disruption (or anyone) isolated it.
# The contained USER is released in the portal: Defender > Actions & submissions (Action center) > History >
# the "Contain user" action > Undo. There is no supported script for that in this repo.
. "$PSScriptRoot\_common.ps1"
Set-PcpSubscription

$h = @{ Authorization = "Bearer $(Get-DefenderApiToken)"; 'Content-Type' = 'application/json' }
$m = (Invoke-RestMethod -Headers $h -Uri "https://api.securitycenter.microsoft.com/api/machines?`$filter=startswith(computerDnsName,'$($PCP.VmName.ToLower())')").value[0]
if (-not $m) { throw "Device $($PCP.VmName) not found in Defender for Endpoint." }

$r = Invoke-RestMethod -Method Post -Headers $h -Uri "https://api.securitycenter.microsoft.com/api/machines/$($m.id)/unisolate" `
        -Body (@{ Comment = 'Release after Perception demo simulation' } | ConvertTo-Json)
Write-Host "Unisolate requested: status $($r.status). Re-run 50-show-alerts.ps1 to confirm it shows 'Unisolate  Succeeded'."
