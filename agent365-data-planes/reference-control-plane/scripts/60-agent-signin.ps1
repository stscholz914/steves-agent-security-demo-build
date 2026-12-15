# Stage B proof helper: make a registered Microsoft Entra agent identity sign in AS ITSELF, so there is a real
# agent sign-in record to follow through the control plane.
#
# How an agent identity authenticates (two steps):
#   1. The agent's BLUEPRINT gets an exchange token with its client secret (scope api://AzureADTokenExchange/.default,
#      fmi_path = the agent identity's object ID). This shows up in the logs as the blueprint principal.
#   2. The AGENT IDENTITY presents that token as a client assertion and asks for a token for Microsoft Graph.
#      This shows up as the agent identity (agentType agenticAppInstance).
#
# It uses the configuration the Agent 365 CLI wrote (a365.generated.config.json). The CLI stores the blueprint secret
# protected for the Windows user who ran it (DPAPI), so this only works on that machine and for that user.
# The secret is never printed or saved. Nothing in Microsoft Graph is changed: it only requests a token.
param(
    [Parameter(Mandatory)][string]$ConfigPath,    # path to a365.generated.config.json
    [Parameter(Mandatory)][string]$TenantId,
    [string]$Scope = 'https://graph.microsoft.com/.default'
)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Security

$cfg = Get-Content $ConfigPath -Raw | ConvertFrom-Json
$blueprint = $cfg.agentBlueprintId
$agent = $cfg.agenticAppId
$secret = [Text.Encoding]::UTF8.GetString([Security.Cryptography.ProtectedData]::Unprotect(
        [Convert]::FromBase64String($cfg.agentBlueprintClientSecret), $null, 'CurrentUser'))

$url = "https://login.microsoftonline.com/$TenantId/oauth2/v2.0/token"
$start = (Get-Date).ToUniversalTime()
$t1 = Invoke-RestMethod -Method Post -Uri $url -Body @{ client_id = $blueprint; client_secret = $secret; scope = 'api://AzureADTokenExchange/.default'
    grant_type = 'client_credentials'; fmi_path = $agent }
$t2 = Invoke-RestMethod -Method Post -Uri $url -Body @{ client_id = $agent; client_assertion = $t1.access_token
    client_assertion_type = 'urn:ietf:params:oauth:client-assertion-type:jwt-bearer'; scope = $Scope; grant_type = 'client_credentials' }
$secret = $null

$b64 = $t2.access_token.Split('.')[1].Replace('-', '+').Replace('_', '/')
$b64 = $b64.PadRight($b64.Length + (4 - $b64.Length % 4) % 4, '=')
$claims = [Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($b64)) | ConvertFrom-Json
Write-Host "Agent identity $($claims.appid) got a token for $($claims.aud) (idtyp=$($claims.idtyp))"
Write-Host "Sign-in time (UTC): $($start.ToString('o'))"
Write-Host 'Look for it in the control plane as a ServicePrincipalSignInLogs record with agent type agenticAppInstance.'
