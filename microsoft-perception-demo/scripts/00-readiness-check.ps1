# Read-only readiness check. Changes nothing.
# Confirms: Microsoft 365 E5/E7 licences, the demo VM is running, Defender for Endpoint is onboarded and healthy on it.
. "$PSScriptRoot\_common.ps1"
Set-PcpSubscription

Write-Host '== Licences (Perception needs Microsoft 365 E5 or E7) =='
$skus = (Invoke-Az rest --method GET --url 'https://graph.microsoft.com/v1.0/subscribedSkus' -o json | ConvertFrom-Json).value
$skus | Where-Object { $_.skuPartNumber -match 'E5|E7|SPE_' } | ForEach-Object {
    '{0}  total={1}  used={2}' -f $_.skuPartNumber, $_.prepaidUnits.enabled, $_.consumedUnits
}
if (-not ($skus | Where-Object { $_.skuPartNumber -match 'E5|E7|SPE_' })) { Write-Warning 'No E5 or E7 SKU found. Perception will not appear in the Defender portal.' }

Write-Host "`n== VM $($PCP.VmName) =="
$state = Invoke-Az vm get-instance-view --subscription $PCP.SubscriptionId -g $PCP.VmResourceGroup -n $PCP.VmName --query "instanceView.statuses[?starts_with(code,'PowerState')].displayStatus | [0]" -o tsv
Write-Host "Power state: $state"
if ($state -notmatch 'running') { Write-Warning 'Start the VM first: az vm start'; return }

Write-Host "`n== On the VM: Sense service, onboarding, Entra join =="
Invoke-VmScript @'
Get-Service Sense, WinDefend | Format-Table Name, Status -AutoSize | Out-String
"OnboardingState: " + (Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows Advanced Threat Protection\Status' -ErrorAction SilentlyContinue).OnboardingState
dsregcmd /status | Select-String 'AzureAdJoined|TenantId'
'@

Write-Host "`n== Defender for Endpoint's view of the VM =="
$h = @{ Authorization = "Bearer $(Get-DefenderApiToken)" }
(Invoke-RestMethod -Headers $h -Uri "https://api.securitycenter.microsoft.com/api/machines?`$filter=startswith(computerDnsName,'$($PCP.VmName.ToLower())')").value |
    Select-Object computerDnsName, healthStatus, riskScore, rbacGroupName, lastSeen | Format-List
Write-Host 'If lastSeen is old, wait a few minutes after the VM starts and re-run.'
