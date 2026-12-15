# Shared helpers. Dot-source this from the numbered scripts. Not meant to be run on its own.

$ErrorActionPreference = 'Stop'

$configPath = Join-Path $PSScriptRoot 'config.ps1'
if (-not (Test-Path $configPath)) { throw "Create scripts\config.ps1 from config.example.ps1 first." }
. $configPath

$GraphAppId = '00000003-0000-0000-c000-000000000000'   # Microsoft Graph
$MgmtAppId  = 'c5393580-f805-4401-95e8-94b7a6ef2fc2'   # Office 365 Management APIs

# Read-only application roles the viewer needs. Roles are looked up by name so no GUIDs are hard-coded.
$GraphRoles = @(
    'AgentIdentity.Read.All', 'AgentInstance.Read.All', 'AgentIdentityBlueprint.Read.All', 'AgentCollection.Read.All',
    'AgentRegistration.Read.All', 'IdentityRiskyAgent.Read.All', 'CopilotPackages.Read.All', 'AuditLogsQuery.Read.All',
    'SecurityAlert.Read.All', 'NetworkAccess.Read.All', 'User.ReadBasic.All'
)
$MgmtRoles = @('ActivityFeed.Read', 'ActivityFeed.ReadDlp')

# The Entra log categories the control plane reads, for the diagnostic setting to the Event Hub (10) or to the workspace (50).
$EntraLogCategories = @('AuditLogs', 'SignInLogs', 'NonInteractiveUserSignInLogs', 'ServicePrincipalSignInLogs',
                        'ManagedIdentitySignInLogs', 'RiskyAgents', 'AgentRiskEvents')

function Invoke-Az {
    # Runs az, fails on a non-zero exit code, returns the text output. A dropped connection is tried again, twice, when that is safe:
    # for a read (show, list, get, exists), and for any command whose failure happened while getting a token, before a request was sent.
    # Other writes are never repeated: a dropped connection does not say whether they happened.
    $prev = $ErrorActionPreference; $ErrorActionPreference = 'Continue'   # az writes warnings to stderr
    $words = @($args | ForEach-Object { "$_".ToLower() })
    $isRead = ($words -contains 'show') -or ($words -contains 'list') -or ($words -contains 'exists') -or ($words -contains 'get')
    try {
        for ($try = 1; $try -le 3; $try++) {
            $out = & az @args 2>&1
            if ($LASTEXITCODE -eq 0 -or "$out" -notmatch 'RemoteDisconnected|Connection aborted|ConnectionError|timed out') { break }
            if (-not ($isRead -or "$out" -match 'acquire_token|obtain_token_by_refresh_token')) { break }
            Start-Sleep -Seconds (5 * $try)
        }
    } finally { $ErrorActionPreference = $prev }
    if ($LASTEXITCODE -ne 0) { throw "az $($args -join ' ') failed:`n$out" }
    return ($out | Where-Object { $_ -notmatch '^WARNING' }) -join "`n"
}

function Set-RcpSubscription {
    Invoke-Az account set --subscription $RCP.SubscriptionId | Out-Null
    $tenant = Invoke-Az account show --query tenantId -o tsv
    if ($tenant.Trim() -ne $RCP.TenantId) { throw "Signed in to tenant $tenant but config says $($RCP.TenantId). Run: az login --tenant $($RCP.TenantId)" }
}

function Grant-AppRole {
    # Grants one application role of a resource app (Graph or Management API) to a service principal. Idempotent.
    param([string]$PrincipalObjectId, [string]$ResourceAppId, [string]$RoleName)
    $resource = Invoke-Az ad sp show --id $ResourceAppId -o json | ConvertFrom-Json
    $role = $resource.appRoles | Where-Object { $_.value -eq $RoleName -and $_.allowedMemberTypes -contains 'Application' }
    if (-not $role) { Write-Warning "Role $RoleName not found on $ResourceAppId (not available in this tenant yet?)"; return }
    $existing = Invoke-Az rest --method GET --url "https://graph.microsoft.com/v1.0/servicePrincipals/$PrincipalObjectId/appRoleAssignments" -o json | ConvertFrom-Json
    if ($existing.value | Where-Object { $_.appRoleId -eq $role.id -and $_.resourceId -eq $resource.id }) { Write-Host "  already granted: $RoleName"; return }
    $body = @{ principalId = $PrincipalObjectId; resourceId = $resource.id; appRoleId = $role.id } | ConvertTo-Json -Compress
    $tmp = New-TemporaryFile
    Set-Content $tmp $body -Encoding ascii
    try {
        Invoke-Az rest --method POST --url "https://graph.microsoft.com/v1.0/servicePrincipals/$PrincipalObjectId/appRoleAssignments" `
            --headers 'Content-Type=application/json' --body "@$tmp" -o none | Out-Null
    } finally { Remove-Item $tmp -Force }
    Write-Host "  granted: $RoleName"
}

function Grant-AllReaderRoles {
    param([string]$PrincipalObjectId)
    foreach ($r in $GraphRoles) { Grant-AppRole $PrincipalObjectId $GraphAppId $r }
    foreach ($r in $MgmtRoles)  { Grant-AppRole $PrincipalObjectId $MgmtAppId $r }
}
