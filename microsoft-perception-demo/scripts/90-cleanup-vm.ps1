# Removes the simulation's artifacts from the demo VM (scheduled task, Run key, Defender exclusion, staging and test folders).
# Does not remove the kit itself; delete C:\PerceptionDemo and the two Public Desktop shortcuts yourself if you want it gone.
param([switch]$RemoveKit)
. "$PSScriptRoot\_common.ps1"
Set-PcpSubscription

$script = "& C:\PerceptionDemo\Invoke-PerceptionAttackSim.ps1 -Stage Cleanup | Out-Null`n"
$script += "schtasks /query /tn 'OneDrive Update Helper' 2>&1 | Select-Object -First 1`n(Get-MpPreference).ExclusionPath"
if ($RemoveKit) {
    $script += "`nRemove-Item C:\PerceptionDemo -Recurse -Force`nGet-ChildItem 'C:\Users\Public\Desktop' -Filter 'Perception Demo*' | Remove-Item -Force"
}
Invoke-VmScript $script
Write-Host 'Cleanup requested. Alerts and incidents in Defender are not removed: resolve them in the portal.'
