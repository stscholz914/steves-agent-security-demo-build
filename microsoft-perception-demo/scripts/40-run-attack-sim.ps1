# Runs the attack simulation on the demo VM through az vm run-command (as SYSTEM) to seed real Defender for Endpoint alerts.
# Run through run-command, the activity is attributed to SYSTEM and did not trigger Defender attack disruption in my build.
# For the live demo, have the END USER run the desktop shortcut instead, so the alerts carry their identity.
# Usage: .\40-run-attack-sim.ps1                 (all four stages, then waits for alerts)
#        .\40-run-attack-sim.ps1 -Stage Recon    (one stage: Recon, Execution, Evasion, Persistence)
param(
    [ValidateSet('All', 'Recon', 'Execution', 'Evasion', 'Persistence')]
    [string]$Stage = 'All',
    [switch]$KeepArtifacts   # by default the artifacts are cleaned up afterwards; the alerts remain
)
. "$PSScriptRoot\_common.ps1"
Set-PcpSubscription

$script = "& C:\PerceptionDemo\Invoke-PerceptionAttackSim.ps1 -Stage $Stage -PauseSeconds 20"
if (-not $KeepArtifacts) { $script += "`n& C:\PerceptionDemo\Invoke-PerceptionAttackSim.ps1 -Stage Cleanup | Out-Null" }
Write-Host "Running stage '$Stage' on $($PCP.VmName). This takes about two minutes."
Invoke-VmScript $script
Write-Host "`nDone. Run .\50-show-alerts.ps1 in 5 to 10 minutes to see the alerts and the incident they joined."
