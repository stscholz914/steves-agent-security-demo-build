# Stage E (containment loop): host the action broker (the write side of the Reference Control Plane).
#  - A SEPARATE web app with its own managed identity, so the read-only viewer never holds write roles.
#  - Tier 0 and 1 roles: SecurityIncident.ReadWrite.All, AgentIdentity.ReadWrite.All, CopilotPackages.ReadWrite.All.
#  - Tier 2 roles (only with -EnableTier2): Policy.ReadWrite.ConditionalAccess and Policy.Read.All. Conditional Access changes are report-only by default.
#  - Entra sign-in with "assignment required"; the same users are the approvers.
#  - Targets are limited by BrokerScope (a regex on display names), so the broker cannot touch other agents.
# Requires: scripts 10 and 30 done, Azure CLI signed in as an Owner/Contributor who can also grant application roles
# (Privileged Role Administrator or Global Administrator) and create app registrations.
param([switch]$EnableTier2)

. "$PSScriptRoot\lib.ps1"
Set-RcpSubscription
$rg = $RCP.ResourceGroup
$app = $RCP.BrokerApp
$brokerDir = Join-Path $PSScriptRoot '..\broker'
$planName = 'asp-rcp-viewer'   # reuse the viewer's plan; the broker is small

$Tier01Roles = @('SecurityIncident.ReadWrite.All', 'AgentIdentity.ReadWrite.All', 'CopilotPackages.ReadWrite.All',
                'SecurityAlert.Read.All', 'AuditLog.Read.All', 'NetworkAccess.Read.All')   # the last three are read-only (risk signals, timing, GSA)
$Tier2Roles  = @('Policy.ReadWrite.ConditionalAccess', 'Policy.Read.All')

Write-Host "1/6 Web app $app with a managed identity (plan $planName)"
$existing = & az webapp show -g $rg -n $app -o json 2>$null
if ($LASTEXITCODE -eq 0 -and $existing) { $web = $existing -join "`n" | ConvertFrom-Json; Write-Host '  web app already exists, reusing it' }
else { $web = Invoke-Az webapp create -g $rg -p $planName -n $app --runtime 'PYTHON:3.12' --assign-identity '[system]' --https-only true -o json | ConvertFrom-Json }
if (-not $web.identity) { $web = Invoke-Az webapp identity assign -g $rg -n $app -o json | ConvertFrom-Json; $web | Add-Member -NotePropertyName identity -NotePropertyValue $web -Force }
$miId = $web.identity.principalId
$host_ = $web.defaultHostName
Write-Host "  identity $miId, host $host_"

Write-Host '2/6 Write roles on the identity'
foreach ($r in $Tier01Roles) { Grant-AppRole $miId $GraphAppId $r }
if ($EnableTier2) { foreach ($r in $Tier2Roles) { Grant-AppRole $miId $GraphAppId $r } }
else { Write-Host '  tier 2 not enabled (re-run with -EnableTier2 to allow Conditional Access changes)' }

# Tool-call rules (drill S3): the broker reads the agent's spans from Log Analytics, so its identity needs Log Analytics Reader on the
# workspace. Each rule in BrokerToolRules is @{ name = '...'; agentId = '<agent identity id>'; allowedTools = @('tool_a', 'tool_b') }.
$toolRules = @($RCP.BrokerToolRules | Where-Object { $_ })
$workspaceId = $null
if ($toolRules.Count -gt 0) {
    Write-Host '2b/6 Log Analytics Reader for tool-call rules'
    $ws = Invoke-Az monitor log-analytics workspace show -g $rg -n $RCP.WorkspaceName -o json | ConvertFrom-Json
    $workspaceId = $ws.customerId
    Invoke-Az role assignment create --assignee-object-id $miId --assignee-principal-type ServicePrincipal --role 'Log Analytics Reader' --scope $ws.id -o none 2>&1 | Out-Null
    Write-Host "  granted on $($RCP.WorkspaceName)"
}

Write-Host '3/6 Sign-in app registration (assignment required)'
$existingAuth = Invoke-Az ad app list --display-name 'rcp-broker-auth' --query '[0]' -o json | ConvertFrom-Json
if ($existingAuth) { $auth = $existingAuth; Write-Host '  reusing the existing sign-in app registration' }
else {
    $auth = Invoke-Az ad app create --display-name 'rcp-broker-auth' --sign-in-audience AzureADMyOrg `
        --web-redirect-uris "https://$host_/.auth/login/aad/callback" --enable-id-token-issuance true -o json | ConvertFrom-Json
}
$authSp = Invoke-Az ad sp list --filter "appId eq '$($auth.appId)'" --query '[0]' -o json | ConvertFrom-Json
if (-not $authSp) { $authSp = Invoke-Az ad sp create --id $auth.appId -o json | ConvertFrom-Json }
$authSecret = (Invoke-Az ad app credential reset --id $auth.appId --display-name broker-easyauth --years 1 --query password -o tsv).Trim()
$tmp = New-TemporaryFile
Set-Content $tmp '{"appRoleAssignmentRequired":true}' -Encoding ascii
try {
    Invoke-Az rest --method PATCH --url "https://graph.microsoft.com/v1.0/servicePrincipals/$($authSp.id)" `
        --headers 'Content-Type=application/json' --body "@$tmp" -o none | Out-Null
} finally { Remove-Item $tmp -Force }
# Tenant-wide consent for the basic sign-in scopes, so assigned users are not stopped by "needs admin approval".
$graphSp = (Invoke-Az ad sp show --id $GraphAppId --query id -o tsv).Trim()
$grant = @{ clientId = $authSp.id; consentType = 'AllPrincipals'; resourceId = $graphSp; scope = 'openid profile email' } | ConvertTo-Json -Compress
$tmp = New-TemporaryFile
Set-Content $tmp $grant -Encoding ascii
try {
    Invoke-Az rest --method POST --url 'https://graph.microsoft.com/v1.0/oauth2PermissionGrants' `
        --headers 'Content-Type=application/json' --body "@$tmp" -o none | Out-Null
} catch { if ("$_" -notmatch 'already exists|Permission entry already exists') { throw } } finally { Remove-Item $tmp -Force }
Write-Host '  granted tenant-wide sign-in consent'
foreach ($upn in $RCP.BrokerUsers) {
    $uid = (Invoke-Az ad user show --id $upn --query id -o tsv).Trim()
    $body = @{ principalId = $uid; resourceId = $authSp.id; appRoleId = '00000000-0000-0000-0000-000000000000' } | ConvertTo-Json -Compress
    $tmp = New-TemporaryFile
    Set-Content $tmp $body -Encoding ascii
    try {
        Invoke-Az rest --method POST --url "https://graph.microsoft.com/v1.0/users/$uid/appRoleAssignments" `
            --headers 'Content-Type=application/json' --body "@$tmp" -o none | Out-Null
    } catch { if ("$_" -notmatch 'already exists|already assigned') { throw } } finally { Remove-Item $tmp -Force }
    Write-Host "  assigned $upn"
}

Write-Host '4/6 App settings and sign-in'
$config = [ordered]@{
    tenantId          = $RCP.TenantId
    allowedTargetRegex = $RCP.BrokerScope
    approvers         = @($RCP.BrokerUsers)
    tier2Enabled      = [bool]$EnableTier2
    miResource        = '00000003-0000-0000-c000-000000000000'
    signals           = [ordered]@{
        enabled = $true; pollSeconds = 30; lookbackMinutes = 240; proposalMinutes = 240
        rules   = @([ordered]@{ name = 'prompt-injection'; titleRegex = 'prompt ?inject|SuspPrompt'; action = 'agent.disable'
                               agentNameRegex = $RCP.BrokerSignalTarget; cooldownMinutes = 60 })
    }
    proposalMinutes   = 30
    mask              = @($RCP.MaskPatterns)
}
if ($toolRules.Count -gt 0) {
    $config['logAnalytics'] = [ordered]@{ workspaceId = $workspaceId }
    foreach ($r in $toolRules) {
        $config.signals.rules += [ordered]@{ name = $r.name; source = 'toolcalls'; agentId = $r.agentId; allowedTools = @($r.allowedTools)
                                             action = 'agent.disable'; cooldownMinutes = 60; lookbackMinutes = 30 }
    }
}
# GSA rules (drill S4): each is @{ name = '...'; agentId = '<agent identity id>'; tools = @('export_customer_pii') }.
foreach ($r in @($RCP.BrokerGsaRules | Where-Object { $_ })) {
    $config.signals.rules += [ordered]@{ name = $r.name; source = 'gsa'; agentId = $r.agentId; tools = @($r.tools); action = 'agent.disable'; cooldownMinutes = 60; lookbackMinutes = 30 }
}
$settings = @(
    @{ name = 'BROKER_CONFIG_JSON'; value = ($config | ConvertTo-Json -Depth 6 -Compress); slotSetting = $false },
    @{ name = 'SCM_DO_BUILD_DURING_DEPLOYMENT'; value = 'false'; slotSetting = $false },
    @{ name = 'WEBSITES_PORT'; value = '8000'; slotSetting = $false },
    @{ name = 'MICROSOFT_PROVIDER_AUTHENTICATION_SECRET'; value = $authSecret; slotSetting = $false }
)
$tmp = New-TemporaryFile
ConvertTo-Json -InputObject $settings -Depth 4 | Set-Content $tmp -Encoding utf8
try { Invoke-Az webapp config appsettings set -g $rg -n $app --settings "@$tmp" -o none | Out-Null } finally { Remove-Item $tmp -Force }
Invoke-Az webapp config set -g $rg -n $app --startup-file 'python broker.py' --always-on true -o none | Out-Null
try { Invoke-Az webapp auth config-version upgrade -g $rg -n $app -o none | Out-Null } catch { if ("$_" -notmatch 'auth v2') { throw } }
Invoke-Az webapp auth microsoft update -g $rg -n $app --client-id $auth.appId `
    --client-secret-setting MICROSOFT_PROVIDER_AUTHENTICATION_SECRET `
    --issuer "https://login.microsoftonline.com/$($RCP.TenantId)/v2.0" --yes -o none | Out-Null
Invoke-Az webapp auth update -g $rg -n $app --enabled true --action RedirectToLoginPage --redirect-provider azureactivedirectory -o none | Out-Null

Write-Host '5/6 Deploy the code (zip deploy)'
$zip = Join-Path ([IO.Path]::GetTempPath()) 'rcp-broker.zip'
Remove-Item $zip -ErrorAction SilentlyContinue
Compress-Archive -Path "$brokerDir\broker.py", "$brokerDir\index.html" -DestinationPath $zip
try { Invoke-Az webapp deploy -g $rg -n $app --src-path $zip --type zip --async true -o none | Out-Null } finally { Remove-Item $zip -Force }

Write-Host '6/6 Check that sign-in is enforced'
Start-Sleep -Seconds 60
$code = & curl.exe -s -o NUL -w '%{http_code}' "https://$host_/api/me"
if ($code -eq '401' -or $code -eq '302') { Write-Host "  OK: an unsigned request gets HTTP $code" }
else { Write-Warning "  An unsigned request got HTTP $code. Stop the app (az webapp stop -g $rg -n $app) and check the sign-in settings." }

Write-Host @"

Broker: https://$host_
Open it signed in as one of: $($RCP.BrokerUsers -join ', ')
Kill switch: az webapp config appsettings set -g $rg -n $app --settings BROKER_READONLY=true
"@
