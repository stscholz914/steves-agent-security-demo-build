# Gives the Recon Agent its read-only permissions: Microsoft Graph application permissions and Azure roles.
# This is what Microsoft's ReconAgent-Permissions.ps1 does (see the Recon Agent setup article), written with az rest.
# You need Privileged Role Administrator (Graph) and Role Based Access Control Administrator (each subscription).
# Safe to re-run: already-granted items are skipped.
. "$PSScriptRoot\_common.ps1"
Set-PcpSubscription

$agent = $PCP.ReconAgentObjectId
if ($agent -like '<*') { throw 'Set ReconAgentObjectId in config.ps1 (Defender portal > Perception > Agents > Recon Agent > Identity > Agent ID).' }

$sp = Invoke-Az rest --method GET --url "https://graph.microsoft.com/v1.0/servicePrincipals/$agent" -o json | ConvertFrom-Json
Write-Host "Agent identity: $($sp.displayName) ($($sp.servicePrincipalType))"

$graphRoles = 'User.Read.All', 'Organization.Read.All', 'GroupMember.Read.All', 'Application.Read.All',
              'DelegatedPermissionGrant.Read.All', 'Policy.Read.All', 'RoleManagement.Read.Directory', 'AuditLog.Read.All'

$graph = (Invoke-Az rest --method GET --url "https://graph.microsoft.com/v1.0/servicePrincipals?`$filter=appId eq '00000003-0000-0000-c000-000000000000'" -o json | ConvertFrom-Json).value[0]
$existing = (Invoke-Az rest --method GET --url "https://graph.microsoft.com/v1.0/servicePrincipals/$agent/appRoleAssignments" -o json | ConvertFrom-Json).value

Write-Host "`nMicrosoft Graph application permissions"
foreach ($name in $graphRoles) {
    $role = $graph.appRoles | Where-Object { $_.value -eq $name -and $_.allowedMemberTypes -contains 'Application' }
    if ($existing | Where-Object { $_.appRoleId -eq $role.id }) { Write-Host "  already granted: $name"; continue }
    $body = @{ principalId = $agent; resourceId = $graph.id; appRoleId = $role.id } | ConvertTo-Json -Compress
    $tmp = New-TemporaryFile; Set-Content $tmp $body -Encoding ascii
    try {
        Invoke-Az rest --method POST --url "https://graph.microsoft.com/v1.0/servicePrincipals/$agent/appRoleAssignments" --headers 'Content-Type=application/json' --body "@$tmp" -o none | Out-Null
        Write-Host "  granted: $name"
    } finally { Remove-Item $tmp -Force }
}

Write-Host "`nAzure roles (read-only)"
foreach ($sub in $PCP.ReconSubscriptionIds) {
    foreach ($role in 'Reader', 'Key Vault Reader', 'Log Analytics Reader', 'Security Reader') {
        try {
            Invoke-Az role assignment create --assignee-object-id $agent --assignee-principal-type ServicePrincipal --role $role --scope "/subscriptions/$sub" -o none | Out-Null
            Write-Host "  $role on $sub"
        } catch { Write-Warning "  $role on $sub : $($_.Exception.Message)" }
    }
}
Write-Host "`nDone. In the portal the Recon Agent status should move from Unknown to Active after its next health check."
