# Stage B: deploy the Reference Control Plane landing zone (database, adapter, API and UI).
#  - Bicep (infra\main.bicep): PostgreSQL (Entra sign-in only), a consumer group, and a web app with a managed identity.
#  - The web app's identity gets the Event Hubs Data Receiver role on the Entra hub only, and a least-privilege database role.
#  - Entra sign-in (App Service Authentication) with "assignment required", switched on BEFORE the code is deployed.
# Requires: scripts 10 and 30 done (resource group, Event Hubs, App Service plan), Azure CLI signed in as an Owner or
# Contributor who can create app registrations, Python with the psycopg package (pip install "psycopg[binary]"),
# and the Bicep tool (az bicep install). Add CoreApp, PostgresName and optionally CoreUsers to config.ps1.

param([switch]$SkipAudit)   # leave the database audit trail (pgaudit) and its one-time restart out

. "$PSScriptRoot\lib.ps1"
Set-RcpSubscription
$rg = $RCP.ResourceGroup
$app = $RCP.CoreApp
$pgName = $RCP.PostgresName
$planName = 'asp-rcp-viewer'
$root = Join-Path $PSScriptRoot '..'
$users = if ($RCP.CoreUsers) { @($RCP.CoreUsers) } else { @($RCP.ViewerUsers) }
$host_ = "$app.azurewebsites.net"
# Where the Entra plane is read from: the Entra hub (default) or a Log Analytics workspace (an alternative; see STAGE-B.md).
$entraSource = if ($RCP.EntraSource) { "$($RCP.EntraSource)".ToLower() } else { 'eventhub' }
if ($entraSource -notin 'eventhub', 'loganalytics') { throw "EntraSource in config.ps1 must be 'eventhub' or 'loganalytics', not '$entraSource'." }

# An automatic shutdown outside this repo can stop the database and drop the plan to Free. Put both back before deploying, or the
# deployment fails ("AlwaysOn cannot be set for this site as the plan does not allow it"). scripts\55-deploy-keeper.ps1 does this
# on a schedule.
$tierNow = (Invoke-Az appservice plan show -g $rg -n $planName --query sku.tier -o tsv).Trim()
if ($tierNow -in 'Free', 'Shared') {
    $wantSku = if ($RCP.PlanSku) { $RCP.PlanSku } else { 'B1' }
    Write-Host "0/8 The App Service plan is on $tierNow; setting it back to $wantSku"
    Invoke-Az appservice plan update -g $rg -n $planName --sku $wantSku -o none | Out-Null
}
$pgNow = (& az postgres flexible-server show -g $rg -n $pgName --query state -o tsv 2>$null)
if ($pgNow -and $pgNow.Trim() -eq 'Stopped') {
    Write-Host "0/8 The database server is stopped; starting it (about 2 minutes)"
    Invoke-Az postgres flexible-server start -g $rg -n $pgName -o none | Out-Null
}

Write-Host '1/8 Who will administer the database (the signed-in user, as a Microsoft Entra administrator)'
$me = Invoke-Az ad signed-in-user show --query '{id:id,upn:userPrincipalName}' -o json | ConvertFrom-Json
Write-Host "  $($me.upn)"
$planLoc = (Invoke-Az appservice plan show -g $rg -n $planName --query location -o tsv).Trim()
$ehLoc = (Invoke-Az eventhubs namespace show -g $rg -n $RCP.EventHubNamespace --query location -o tsv).Trim() -replace '\s', ''

Write-Host '2/8 Sign-in app registration (assignment required)'
$existing = Invoke-Az ad app list --display-name 'rcp-core-auth' --query '[0]' -o json | ConvertFrom-Json
if ($existing) { $auth = $existing; Write-Host '  reusing the existing sign-in app registration' }
else {
    $auth = Invoke-Az ad app create --display-name 'rcp-core-auth' --sign-in-audience AzureADMyOrg `
        --web-redirect-uris "https://$host_/.auth/login/aad/callback" --enable-id-token-issuance true -o json | ConvertFrom-Json
}
$authSp = (Invoke-Az ad sp list --filter "appId eq '$($auth.appId)'" --query '[0]' -o json | ConvertFrom-Json)
if (-not $authSp) { $authSp = Invoke-Az ad sp create --id $auth.appId -o json | ConvertFrom-Json }
$authSecret = (Invoke-Az ad app credential reset --id $auth.appId --display-name core-easyauth --years 1 --query password -o tsv).Trim()
$tmp = New-TemporaryFile
Set-Content $tmp '{"appRoleAssignmentRequired":true}' -Encoding ascii
try {
    Invoke-Az rest --method PATCH --url "https://graph.microsoft.com/v1.0/servicePrincipals/$($authSp.id)" `
        --headers 'Content-Type=application/json' --body "@$tmp" -o none | Out-Null
} finally { Remove-Item $tmp -Force }
$graphSp = (Invoke-Az ad sp show --id $GraphAppId --query id -o tsv).Trim()
$grant = @{ clientId = $authSp.id; consentType = 'AllPrincipals'; resourceId = $graphSp; scope = 'openid profile email' } | ConvertTo-Json -Compress
$tmp = New-TemporaryFile
Set-Content $tmp $grant -Encoding ascii
try {
    Invoke-Az rest --method POST --url 'https://graph.microsoft.com/v1.0/oauth2PermissionGrants' `
        --headers 'Content-Type=application/json' --body "@$tmp" -o none | Out-Null
} catch { if ("$_" -notmatch 'already exists|Permission entry already exists') { throw } } finally { Remove-Item $tmp -Force }
foreach ($upn in $users) {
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

Write-Host "3/8 Bicep deployment (PostgreSQL $($RCP.PostgresSku), about 5 minutes)"
$masks = ConvertTo-Json -InputObject @($RCP.MaskPatterns) -Compress
$params = @{
    location = @{ value = $planLoc }; postgresLocation = @{ value = $(if ($RCP.PostgresRegion) { $RCP.PostgresRegion } else { $planLoc }) }; postgresName = @{ value = $pgName }; entraAdminObjectId = @{ value = $me.id }
    entraAdminName = @{ value = $me.upn }; appName = @{ value = $app }; planName = @{ value = $planName }
    ehNamespaceName = @{ value = $RCP.EventHubNamespace }; observabilityLocation = @{ value = $ehLoc }; workspaceName = @{ value = $RCP.WorkspaceName }; appInsightsName = @{ value = $RCP.AppInsightsName }
    agentRegex = @{ value = (@('Agent365') + @($RCP.AgentPatterns) | Select-Object -Unique) -join '|' }; masksJson = @{ value = $masks }; skipSources = @{ value = $(if ($RCP.CoreSkipSources) { $RCP.CoreSkipSources } else { '' }) }; postgresSku = @{ value = $RCP.PostgresSku }
    auditors = @{ value = $(if ($RCP.Auditors) { @($RCP.Auditors) -join ',' } else { '' }) }
    copilotUsers = @{ value = $(if ($RCP.CopilotUsers) { @($RCP.CopilotUsers) -join ',' } else { '' }) }
    dataverseUrl = @{ value = $(if ($RCP.DataverseUrl) { [string]$RCP.DataverseUrl } else { '' }) }
    copilotStudioBots = @{ value = $(if ($RCP.CopilotStudioBots) { @($RCP.CopilotStudioBots) -join ',' } else { '' }) }
    storeContent = @{ value = $(if ($RCP.StoreContent) { 'true' } else { 'false' }) }
    estateExclude = @{ value = $(if ($RCP.EstateExclude) { $RCP.EstateExclude } else { '' }) }
    joinTarget = @{ value = $(if ($RCP.JoinTarget) { [string]$RCP.JoinTarget } else { '0.95' }) }
    entraSource = @{ value = $entraSource }
}
$pf = Join-Path ([IO.Path]::GetTempPath()) 'rcp-core-params.json'
@{ '$schema' = 'https://schema.management.azure.com/schemas/2019-04-01/deploymentParameters.json#'; contentVersion = '1.0.0.0'; parameters = $params } |
    ConvertTo-Json -Depth 8 | Set-Content $pf -Encoding utf8
try {
    $dep = Invoke-Az deployment group create -g $rg -n rcp-core --template-file (Join-Path $root 'infra\main.bicep') --parameters "@$pf" -o json | ConvertFrom-Json
} finally { Remove-Item $pf -Force -ErrorAction SilentlyContinue }
$pgHost = $dep.properties.outputs.postgresHost.value
Write-Host "  database $pgHost, web app $($dep.properties.outputs.appHost.value)"

if ($entraSource -eq 'loganalytics') {
    Write-Host '3a/8 Entra diagnostic setting to the Log Analytics workspace (no key needed)'
    $body = @{ properties = @{ workspaceId = $dep.properties.outputs.workspaceResourceId.value
                               logs = @($EntraLogCategories | ForEach-Object { @{ category = $_; enabled = $true } }) } } | ConvertTo-Json -Depth 6 -Compress
    $tmp = New-TemporaryFile
    Set-Content $tmp $body -Encoding ascii
    try {
        Invoke-Az rest --method PUT --url 'https://management.azure.com/providers/microsoft.aadiam/diagnosticSettings/rcp-eval-entra-loganalytics?api-version=2017-04-01' `
            --headers 'Content-Type=application/json' --body "@$tmp" -o none | Out-Null
    } finally { Remove-Item $tmp -Force }
    Write-Host '  rcp-eval-entra-loganalytics (the core no longer reads the Event Hub setting rcp-eval-entra-agent-identity from script 10; the viewer still does, so keep it if you run the viewer)'
}

Write-Host '3b/8 Read-only roles for the web app identity (agent registry in Graph, Purview audit feed)'
Grant-AppRole $dep.properties.outputs.appPrincipalId.value $GraphAppId 'AgentIdentity.Read.All'
Grant-AppRole $dep.properties.outputs.appPrincipalId.value $GraphAppId 'CopilotPackages.Read.All'
Grant-AppRole $dep.properties.outputs.appPrincipalId.value $GraphAppId 'ThreatHunting.Read.All'
Grant-AppRole $dep.properties.outputs.appPrincipalId.value $GraphAppId 'User.ReadBasic.All'   # names for owners and sponsors
if ($RCP.CopilotUsers) { Grant-AppRole $dep.properties.outputs.appPrincipalId.value $GraphAppId 'AiEnterpriseInteraction.Read.All' }   # Copilot prompts and responses of the listed users
Grant-AppRole $dep.properties.outputs.appPrincipalId.value $MgmtAppId 'ActivityFeed.Read'
Grant-AppRole $dep.properties.outputs.appPrincipalId.value $MgmtAppId 'ActivityFeed.ReadDlp'
# The agent under test needs the Application Insights connection string. It is not a password, but keep it out of the repo.
$aiFile = if ($RCP.AppInsightsFile) { $RCP.AppInsightsFile } else { Join-Path $env:USERPROFILE '.rcp\appinsights.txt' }
New-Item -ItemType Directory (Split-Path $aiFile) -Force | Out-Null
Set-Content $aiFile $dep.properties.outputs.appInsightsConnectionString.value -Encoding ascii
Write-Host "  Application Insights connection string saved to $aiFile"

Write-Host '4/8 Sign-in settings (before any code is deployed)'
Invoke-Az webapp config appsettings set -g $rg -n $app --settings "MICROSOFT_PROVIDER_AUTHENTICATION_SECRET=$authSecret" -o none | Out-Null
try { Invoke-Az webapp auth config-version upgrade -g $rg -n $app -o none | Out-Null } catch { if ("$_" -notmatch 'auth v2') { throw } }
Invoke-Az webapp auth microsoft update -g $rg -n $app --client-id $auth.appId --client-secret-setting MICROSOFT_PROVIDER_AUTHENTICATION_SECRET `
    --issuer "https://login.microsoftonline.com/$($RCP.TenantId)/v2.0" --yes -o none | Out-Null
Invoke-Az webapp auth update -g $rg -n $app --enabled true --action RedirectToLoginPage --redirect-provider azureactivedirectory -o none | Out-Null

if (-not $SkipAudit) {
    Write-Host '4b/8 Database audit trail (pgaudit). The first time, this restarts the database once (about 1 to 2 minutes).'
    $pgArgs = @('-g', $rg, '-s', $pgName)
    $libs = (Invoke-Az postgres flexible-server parameter show @pgArgs -n shared_preload_libraries --query value -o tsv).Trim()
    $exts = (Invoke-Az postgres flexible-server parameter show @pgArgs -n azure.extensions --query value -o tsv).Trim()
    $restart = $false
    if ($libs -notmatch 'pgaudit') {
        $new = (@($libs -split ',' | Where-Object { $_ }) + 'pgaudit') -join ','
        Invoke-Az postgres flexible-server parameter set @pgArgs -n shared_preload_libraries --value $new -o none | Out-Null
        $restart = $true
    }
    if ($exts -notmatch 'pgaudit') {
        $new = (@($exts -split ',' | Where-Object { $_ }) + 'pgaudit') -join ','
        Invoke-Az postgres flexible-server parameter set @pgArgs -n azure.extensions --value $new -o none | Out-Null
    }
    foreach ($kv in @(@('log_connections', 'on'), @('log_disconnections', 'on'), @('pgaudit.log_catalog', 'off'))) {
        Invoke-Az postgres flexible-server parameter set @pgArgs -n $kv[0] --value $kv[1] -o none | Out-Null
    }
    $pending = (Invoke-Az postgres flexible-server parameter show @pgArgs -n shared_preload_libraries --query isConfigPendingRestart -o tsv).Trim()
    if ($restart -or $pending -eq 'true') {
        Invoke-Az postgres flexible-server restart -g $rg -n $pgName -o none | Out-Null
        Write-Host '  database restarted'
    } else { Write-Host '  already set up' }
}

Write-Host '5/8 Temporary database firewall rule for this machine'
$ip = (& curl.exe -s https://api.ipify.org).Trim()
Invoke-Az postgres flexible-server firewall-rule create -g $rg --server-name $pgName --name rcp-setup-temp --start-ip-address $ip --end-ip-address $ip -o none | Out-Null
try {
    Write-Host '6/8 Schema and database role for the web app identity'
    & python (Join-Path $root 'infra\init-db.py') --host $pgHost --admin $me.upn --app $app --schema-dir (Join-Path $root 'schema')
    if ($LASTEXITCODE -ne 0) { throw 'init-db.py failed' }
} finally {
    Invoke-Az postgres flexible-server firewall-rule delete -g $rg --server-name $pgName --name rcp-setup-temp --yes -o none 2>$null | Out-Null
    Write-Host '  temporary firewall rule removed'
}

Write-Host '7/8 Deploy the code (zip deploy, about 3 minutes)'
$stage = Join-Path ([IO.Path]::GetTempPath()) 'rcp-core-stage'
Remove-Item $stage -Recurse -Force -ErrorAction SilentlyContinue
New-Item -ItemType Directory $stage | Out-Null
Copy-Item (Join-Path $root 'ui') $stage -Recurse
Copy-Item (Join-Path $root 'adapters') $stage -Recurse
Copy-Item (Join-Path $root 'schema') $stage -Recurse
Copy-Item (Join-Path $root 'ui\requirements.txt') (Join-Path $stage 'requirements.txt')
Get-ChildItem $stage -Recurse -Directory -Filter __pycache__ | Remove-Item -Recurse -Force
$zip = Join-Path ([IO.Path]::GetTempPath()) 'rcp-core.zip'
Remove-Item $zip -ErrorAction SilentlyContinue
# Windows PowerShell 5.1 Compress-Archive writes backslash paths that Linux does not unpack into folders, so zip with Python.
& python -c "import os,sys,zipfile; d=sys.argv[1]; z=zipfile.ZipFile(sys.argv[2],'w',zipfile.ZIP_DEFLATED); [z.write(os.path.join(r,f),os.path.relpath(os.path.join(r,f),d).replace(os.sep,'/')) for r,ds,fs in os.walk(d) for f in fs]; z.close()" $stage $zip
if ($LASTEXITCODE -ne 0) { throw 'Could not build the zip' }
try { Invoke-Az webapp deploy -g $rg -n $app --src-path $zip --type zip --async true --track-status false -o none | Out-Null } finally { Remove-Item $zip, $stage -Recurse -Force -ErrorAction SilentlyContinue }

Write-Host '8/8 Check that sign-in is enforced (the build can take several minutes; waiting up to 8)'
$code = ''
for ($i = 0; $i -lt 16; $i++) {
    Start-Sleep -Seconds 30
    $code = & curl.exe -s -o NUL -w '%{http_code}' --max-time 30 "https://$host_/api/status"
    if ($code -in '401', '302', '200') { break }
}
if ($code -eq '401' -or $code -eq '302') { Write-Host "  OK: an unsigned request gets HTTP $code" }
elseif ($code -eq '200') { Write-Warning "  An unsigned request got HTTP 200: sign-in is not enforced. Stop the app (az webapp stop -g $rg -n $app) and check the sign-in settings." }
else { Write-Warning "  The app is not answering yet (HTTP $code), probably still building. Check again in a few minutes: an unsigned request should get 401." }

Write-Host @"

Control plane: https://$host_  (open it signed in as one of: $($users -join ', '))
The first start takes a few minutes (build, then the adapter reads the last 24 hours of Entra records).
"@
