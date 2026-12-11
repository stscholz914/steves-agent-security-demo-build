# Copilot Studio conversations: check, and if needed repair, what the control plane's identity may do in one Dataverse environment.
# It must be an APPLICATION USER of the environment (DataverseUrl in config.ps1) holding ONE role, Bot Transcript Viewer, which reads
# conversation transcripts (of every agent in the environment) and nothing else. This script
#   - finds the web app's managed identity among the environment's application users,
#   - gives it Bot Transcript Viewer if it is missing, and takes away every other role it holds.
# It does not add the application user: the Power Platform call that does that gives it System Administrator. Add it in the Power Platform
# admin center: the environment, Settings, Users + permissions, Application users, New app user, app id as printed below, and choose the
# Bot Transcript Viewer role there. Then run this script to confirm.
# Changing roles needs a System Administrator of the environment (az login as one). Without that it only reports, and says so.
# Safe to run again. Afterwards set CopilotStudioBots = @('<agent id>') in config.ps1 (agent settings, Advanced, Metadata) and run 50-deploy-core.ps1.

. "$PSScriptRoot\lib.ps1"
Set-RcpSubscription
if (-not $RCP.DataverseUrl) { throw 'Set DataverseUrl in config.ps1 first (https://<org>.crm.dynamics.com).' }
$dv = ([string]$RCP.DataverseUrl).TrimEnd('/')
$mi = (Invoke-Az webapp identity show -g $RCP.ResourceGroup -n $RCP.CoreApp --query principalId -o tsv).Trim()
$appId = (Invoke-Az ad sp show --id $mi --query appId -o tsv).Trim()
$token = (Invoke-Az account get-access-token --resource $dv --query accessToken -o tsv).Trim()
$h = @{ Authorization = "Bearer $token"; Accept = 'application/json'; 'OData-MaxVersion' = '4.0'; 'OData-Version' = '4.0' }
$api = "$dv/api/data/v9.2"

Write-Host "1/3 Application user for $($RCP.CoreApp), app id $appId, in $dv"
$user = (Invoke-RestMethod -Uri "$api/systemusers?`$select=systemuserid,fullname,isdisabled,_businessunitid_value&`$filter=applicationid eq $appId" -Headers $h).value | Select-Object -First 1
if (-not $user) { throw "The identity is not an application user of this environment. Add it in the Power Platform admin center (New app user, app id $appId, role Bot Transcript Viewer), then run this script again." }
Write-Host "  found: $($user.fullname)$(if ($user.isdisabled) { ' (DISABLED)' })"

Write-Host '2/3 Roles'
$wanted = (Invoke-RestMethod -Uri "$api/roles?`$select=roleid,name&`$filter=name eq 'Bot Transcript Viewer' and _businessunitid_value eq $($user._businessunitid_value)" -Headers $h).value | Select-Object -First 1
if (-not $wanted) { throw 'The Bot Transcript Viewer role was not found in the application user''s business unit.' }
$now = @((Invoke-RestMethod -Uri "$api/systemusers($($user.systemuserid))/systemuserroles_association?`$select=roleid,name" -Headers $h).value)
$extra = @($now | Where-Object { $_.roleid -ne $wanted.roleid })
$missing = -not ($now | Where-Object { $_.roleid -eq $wanted.roleid })
Write-Host "  roles now: $(($now.name) -join ', ')"
try {
    if ($missing) {
        Invoke-RestMethod -Method Post -Headers $h -ContentType 'application/json' -Uri "$api/systemusers($($user.systemuserid))/systemuserroles_association/`$ref" `
            -Body (@{ '@odata.id' = "$api/roles($($wanted.roleid))" } | ConvertTo-Json -Compress) | Out-Null
        Write-Host '  assigned Bot Transcript Viewer'
    }
    foreach ($r in $extra) {
        Invoke-RestMethod -Method Delete -Headers $h -Uri "$api/systemusers($($user.systemuserid))/systemuserroles_association($($r.roleid))/`$ref" | Out-Null
        Write-Host "  removed: $($r.name)"
    }
} catch {
    throw "Could not change the roles ($($_.Exception.Message)). That needs a System Administrator of the environment; change them in the Power Platform admin center instead."
}

Write-Host '3/3 Check'
$final = @((Invoke-RestMethod -Uri "$api/systemusers($($user.systemuserid))/systemuserroles_association?`$select=name" -Headers $h).value.name)
Write-Host "  roles now: $($final -join ', ')"
if ($final.Count -ne 1 -or $final[0] -ne 'Bot Transcript Viewer') { throw 'The application user does not hold exactly the Bot Transcript Viewer role.' }
Write-Host 'Done. The identity can read conversation transcripts (every agent in this environment) and nothing else.'
