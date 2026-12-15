# Stage A, step 1: create the landing zone for planes 1 and 3 (and the hub for plane 2).
#  - a resource group, tagged and deletable in one command
#  - an Event Hubs namespace (Standard, 1 throughput unit) with three hubs
#  - a SECOND Entra diagnostic setting that sends agent-relevant log categories to the entra hub
# It never edits an existing diagnostic setting, so a shared setting in the tenant is left alone.
# Requires: Azure CLI, signed in as an account that can create resources in the subscription and can
# create Entra diagnostic settings (Security Administrator or Global Administrator).

. "$PSScriptRoot\lib.ps1"
Set-RcpSubscription

Write-Host "1/4 Resource group $($RCP.ResourceGroup)"
Invoke-Az group create -n $RCP.ResourceGroup -l $RCP.Location --tags purpose=agent365-eval-rcp delete-ok=true -o none | Out-Null

Write-Host "2/4 Event Hubs namespace $($RCP.EventHubNamespace)"
Invoke-Az eventhubs namespace create -g $RCP.ResourceGroup -n $RCP.EventHubNamespace -l $RCP.Location `
    --sku Standard --capacity 1 --tags purpose=agent365-eval-rcp -o none | Out-Null
# An organisation policy can switch key (SAS) authentication off on every namespace; one did in the second test tenant, whatever we asked for.
# It did not stop the Entra export, which still delivered, so this only says so. Consumers read with Entra ID roles and use no key.
$keysOff = (Invoke-Az eventhubs namespace show -g $RCP.ResourceGroup -n $RCP.EventHubNamespace --query disableLocalAuth -o tsv).Trim() -eq 'true'
if ($keysOff) {
    Write-Host '  note: key (SAS) authentication is off on this namespace (a policy probably sets it). In the second test tenant the Entra export delivered to such a namespace anyway.'
}

Write-Host "3/4 Event hubs"
foreach ($hub in $RCP.EventHubs) {
    Invoke-Az eventhubs eventhub create -g $RCP.ResourceGroup --namespace-name $RCP.EventHubNamespace -n $hub `
        --partition-count 2 --retention-time-in-hours 24 --cleanup-policy Delete -o none | Out-Null
    Write-Host "  $hub"
}

Write-Host "4/4 Entra diagnostic setting rcp-eval-entra-agent-identity"
# Entra diagnostic settings need a namespace-level shared access rule. Consumers do not use it: they read with Entra ID roles.
$ruleId = Invoke-Az eventhubs namespace authorization-rule show -g $RCP.ResourceGroup --namespace-name $RCP.EventHubNamespace `
    -n RootManageSharedAccessKey --query id -o tsv
$categories = $EntraLogCategories
$body = @{
    properties = @{
        eventHubAuthorizationRuleId = $ruleId.Trim()
        eventHubName                = 'entra-agent-identity'
        logs                        = @($categories | ForEach-Object { @{ category = $_; enabled = $true } })
    }
} | ConvertTo-Json -Depth 6 -Compress
$tmp = New-TemporaryFile
Set-Content $tmp $body -Encoding ascii
try {
    Invoke-Az rest --method PUT `
        --url 'https://management.azure.com/providers/microsoft.aadiam/diagnosticSettings/rcp-eval-entra-agent-identity?api-version=2017-04-01' `
        --headers 'Content-Type=application/json' --body "@$tmp" -o none | Out-Null
} finally { Remove-Item $tmp -Force }

Write-Host @"

Done. Records from Entra should reach the 'entra-agent-identity' hub, but a NEW Entra diagnostic setting can take hours to start. In the
second test tenant nothing arrived for five hours, and the hub then also carried events up to 12 hours older than the first message, at a
steady 12-hour lag; a Log Analytics destination got only new events. Create it a day ahead, and do not diagnose an empty hub in the first
hours. Check it in the portal: Event Hubs namespace > entra-agent-identity > Data Explorer.

Still manual (a human with the right role must do it in the Defender portal):
  Microsoft Defender portal > System > Settings > Microsoft Defender XDR > Streaming API > Add
  Target: Event Hub, namespace $($RCP.EventHubNamespace), hub 'defender-agent-security'.
  Tick AlertInfo, AlertEvidence, BehaviorInfo, BehaviorEntities, CloudAppEvents and any agent table.
  Leave the high-volume Device* tables off unless you want to size the cost (about 75 events a minute from one idle VM).
"@
