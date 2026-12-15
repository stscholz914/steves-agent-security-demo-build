# Keeper: deploy the small Logic App that restarts the database, restores the App Service plan SKU and keeps Always On on, when
# something outside the control plane (an automatic lab shutdown) switches them off. See infra\keeper.bicep and KEEPER.md.
# Requires: the control plane deployed (scripts 30, 50), Azure CLI signed in as an Owner (it assigns Contributor on the resource
# group to the keeper's managed identity), and the Bicep tool.
# Optional in config.ps1: KeeperIntervalMinutes (default 10), PlanSku (default B1) and PlanTier (default Basic).

. "$PSScriptRoot\lib.ps1"
Set-RcpSubscription
$rg = $RCP.ResourceGroup
$root = Join-Path $PSScriptRoot '..'
$sites = @($RCP.CoreApp, $RCP.ViewerApp) + $(if ($RCP.BrokerApp) { @($RCP.BrokerApp) } else { @() }) | Where-Object { $_ }
$sku = if ($RCP.PlanSku) { $RCP.PlanSku } else { 'B1' }
$tier = if ($RCP.PlanTier) { $RCP.PlanTier } else { 'Basic' }
$interval = if ($RCP.KeeperIntervalMinutes) { [int]$RCP.KeeperIntervalMinutes } else { 10 }

Write-Host "Deploying the keeper: checks every $interval minutes; keeps $($RCP.PostgresName) started, plan asp-rcp-viewer on $sku, and Always On for $($sites -join ', ')"
$params = @{
    postgresName = @{ value = $RCP.PostgresName }; planName = @{ value = 'asp-rcp-viewer' }; siteNames = @{ value = @($sites) }
    planSku = @{ value = $sku }; planTier = @{ value = $tier }; intervalMinutes = @{ value = $interval }
}
$pf = New-TemporaryFile
@{ '$schema' = 'https://schema.management.azure.com/schemas/2019-04-01/deploymentParameters.json#'; contentVersion = '1.0.0.0'; parameters = $params } |
    ConvertTo-Json -Depth 10 | Set-Content $pf -Encoding ascii
try {
    $dep = Invoke-Az deployment group create -g $rg -n rcp-keeper --template-file (Join-Path $root 'infra\keeper.bicep') --parameters "@$pf" -o json | ConvertFrom-Json
} finally { Remove-Item $pf -Force }
Write-Host "  keeper: $($dep.properties.outputs.keeperName.value), identity $($dep.properties.outputs.principalId.value)"
Write-Host 'Done. Run history (portal: Logic App > Overview > Runs history) shows each check; a run that started the database or restored the plan is a repair.'
