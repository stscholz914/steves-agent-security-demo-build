# Stage A, step 3: host the viewer in Azure so it shows live data from the tenant.
#  - App Service (Linux, Python 3.12) with a system-assigned managed identity. No secret is used to read data.
#  - Azure Event Hubs Data Receiver on the three hubs only.
#  - Read-only Graph and Office 365 Management API application roles on the managed identity.
#  - Entra sign-in (App Service Authentication) with "assignment required", so only listed users get in.
#  - Sign-in is switched on BEFORE the code is deployed, so the page is never reachable without it.
# Requires: scripts 10 done, Azure CLI signed in as an Owner/Contributor of the resource group who can also
# grant application roles (Privileged Role Administrator or Global Administrator) and create app registrations.

. "$PSScriptRoot\lib.ps1"
Set-RcpSubscription
$rg = $RCP.ResourceGroup
$app = $RCP.ViewerApp
$viewerDir = Join-Path $PSScriptRoot '..\viewer'
$planName = 'asp-rcp-viewer'

Write-Host "1/8 App Service plan $planName ($($RCP.ViewerSku), $($RCP.ViewerPlanRegion))"
try {
    Invoke-Az appservice plan create -g $rg -n $planName --is-linux --sku $RCP.ViewerSku -l $RCP.ViewerPlanRegion -o none | Out-Null
} catch {
    if ("$_" -match 'quota') { throw "No $($RCP.ViewerSku) quota in $($RCP.ViewerPlanRegion). Set ViewerPlanRegion in config.ps1 to another region (for example westus3) and re-run." }
    throw
}

Write-Host "2/8 Web app $app with a managed identity"
$existingApp = & az webapp show -g $rg -n $app -o json 2>$null
if ($LASTEXITCODE -eq 0 -and $existingApp) { $web = $existingApp -join "`n" | ConvertFrom-Json; Write-Host '  web app already exists, reusing it' }
else { $web = Invoke-Az webapp create -g $rg -p $planName -n $app --runtime 'PYTHON:3.12' --assign-identity '[system]' --https-only true -o json | ConvertFrom-Json }
if (-not $web.identity) { $web = Invoke-Az webapp identity assign -g $rg -n $app -o json | ConvertFrom-Json; $web | Add-Member -NotePropertyName identity -NotePropertyValue $web -Force }
$miId = $web.identity.principalId
$host_ = $web.defaultHostName
Write-Host "  identity $miId, host $host_"

Write-Host '3/8 Event Hubs Data Receiver on the three hubs'
foreach ($hub in $RCP.EventHubs) {
    $scope = (Invoke-Az eventhubs eventhub show -g $rg --namespace-name $RCP.EventHubNamespace -n $hub --query id -o tsv).Trim()
    for ($i = 1; $i -le 6; $i++) {
        try {
            Invoke-Az role assignment create --assignee-object-id $miId --assignee-principal-type ServicePrincipal `
                --role 'Azure Event Hubs Data Receiver' --scope $scope -o none | Out-Null
            Write-Host "  $hub"; break
        } catch {
            if ("$_" -match 'already exists|RoleAssignmentExists') { Write-Host "  $hub (already assigned)"; break }
            if ($i -eq 6) { throw }; Start-Sleep -Seconds 10   # a new identity can take a moment to appear
        }
    }
}

Write-Host '4/8 Read-only Graph and Management API roles on the identity'
Grant-AllReaderRoles -PrincipalObjectId $miId

Write-Host '5/8 Sign-in app registration (assignment required)'
$existingAuth = Invoke-Az ad app list --display-name 'rcp-viewer-auth' --query '[0]' -o json | ConvertFrom-Json
if ($existingAuth) { $auth = $existingAuth; Write-Host '  reusing the existing sign-in app registration' }
else {
    $auth = Invoke-Az ad app create --display-name 'rcp-viewer-auth' --sign-in-audience AzureADMyOrg `
        --web-redirect-uris "https://$host_/.auth/login/aad/callback" --enable-id-token-issuance true -o json | ConvertFrom-Json
}
$authSp = Invoke-Az ad sp list --filter "appId eq '$($auth.appId)'" --query '[0]' -o json | ConvertFrom-Json
if (-not $authSp) { $authSp = Invoke-Az ad sp create --id $auth.appId -o json | ConvertFrom-Json }
$authSecret = (Invoke-Az ad app credential reset --id $auth.appId --display-name viewer-easyauth --years 1 --query password -o tsv).Trim()
$tmp = New-TemporaryFile
Set-Content $tmp '{"appRoleAssignmentRequired":true}' -Encoding ascii
try {
    Invoke-Az rest --method PATCH --url "https://graph.microsoft.com/v1.0/servicePrincipals/$($authSp.id)" `
        --headers 'Content-Type=application/json' --body "@$tmp" -o none | Out-Null
} finally { Remove-Item $tmp -Force }
foreach ($upn in $RCP.ViewerUsers) {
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

Write-Host '6/8 App settings and sign-in'
$mask = @($RCP.MaskPatterns) + @(
    @{ pattern = [regex]::Escape($RCP.EventHubNamespace); replacement = '<event-hubs-namespace>' },
    @{ pattern = [regex]::Escape($app);                   replacement = '<viewer-app>' })
$config = [ordered]@{
    tenantId            = $RCP.TenantId
    namespace           = "$($RCP.EventHubNamespace).servicebus.windows.net"
    hubs                = @{ entra = 'entra-agent-identity'; otel = 'agent365-otel-execution'; defender = 'defender-agent-security' }
    lookbackMinutes     = 180
    pollSeconds         = 120
    purviewContentTypes = @('Audit.General', 'DLP.All')
    purviewScope        = @($RCP.AgentPatterns)
    agentRegex          = (@($RCP.AgentPatterns) -join '|')
    inventoryNameFilter = '.'
    stageNotes          = @{
        entra      = 'Stage A: delivery is proven; if empty, no agent has been created or changed in the lookback window.'
        execution  = 'Stage C: run an SDK agent so execution spans appear.'
        security   = 'Stage A: add the alert and behavior tables to the Defender streaming setting.'
        compliance = 'Stage D: audit records can take up to 12 hours to appear after the subscription starts.'
        inventory  = 'Stage E: agent identities appear once an agent is registered.'
    }
    mask                = $mask
}
$settings = @(
    @{ name = 'RCP_CONFIG_JSON'; value = ($config | ConvertTo-Json -Depth 6 -Compress); slotSetting = $false },
    @{ name = 'SCM_DO_BUILD_DURING_DEPLOYMENT'; value = 'true'; slotSetting = $false },
    @{ name = 'WEBSITES_PORT'; value = '8000'; slotSetting = $false },
    @{ name = 'MICROSOFT_PROVIDER_AUTHENTICATION_SECRET'; value = $authSecret; slotSetting = $false }
)
$tmp = New-TemporaryFile
ConvertTo-Json -InputObject $settings -Depth 4 | Set-Content $tmp -Encoding utf8
try { Invoke-Az webapp config appsettings set -g $rg -n $app --settings "@$tmp" -o none | Out-Null } finally { Remove-Item $tmp -Force }
Invoke-Az webapp config set -g $rg -n $app --startup-file 'python server.py' --always-on true -o none | Out-Null

try { Invoke-Az webapp auth config-version upgrade -g $rg -n $app -o none | Out-Null } catch { if ("$_" -notmatch 'auth v2') { throw } }
Invoke-Az webapp auth microsoft update -g $rg -n $app --client-id $auth.appId `
    --client-secret-setting MICROSOFT_PROVIDER_AUTHENTICATION_SECRET `
    --issuer "https://login.microsoftonline.com/$($RCP.TenantId)/v2.0" --yes -o none | Out-Null
Invoke-Az webapp auth update -g $rg -n $app --enabled true --action RedirectToLoginPage --redirect-provider azureactivedirectory -o none | Out-Null

Write-Host '7/8 Deploy the code (zip deploy, about 2 minutes)'
$zip = Join-Path ([IO.Path]::GetTempPath()) 'rcp-viewer.zip'
Remove-Item $zip -ErrorAction SilentlyContinue
Compress-Archive -Path "$viewerDir\server.py", "$viewerDir\index.html", "$viewerDir\requirements.txt" -DestinationPath $zip
try { Invoke-Az webapp deploy -g $rg -n $app --src-path $zip --type zip --timeout 600 -o none | Out-Null } finally { Remove-Item $zip -Force }

Write-Host '8/8 Check that sign-in is enforced'
Start-Sleep -Seconds 30
$code = & curl.exe -s -o NUL -w '%{http_code}' "https://$host_/api/status"
if ($code -eq '401' -or $code -eq '302') { Write-Host "  OK: an unsigned request gets HTTP $code" }
else { Write-Warning "  An unsigned request got HTTP $code. Stop the app (az webapp stop -g $rg -n $app) and check the sign-in settings." }

Write-Host @"

Viewer: https://$host_
Open it in a browser signed in as one of: $($RCP.ViewerUsers -join ', ')
First start takes a few minutes (container start plus loading recent Event Hub records).
The Purview audit subscriptions start on the first run. Audit content can take up to 12 hours to appear.
"@
