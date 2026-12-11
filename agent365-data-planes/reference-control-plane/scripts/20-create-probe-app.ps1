# Optional. Creates a read-only app registration (rcp-probe) for running the viewer on your own machine
# or for testing the Graph and Purview calls with app-only tokens. The hosted viewer does NOT need it:
# it uses a managed identity (script 30).
#
# - Grants read-only application roles only. The action that disables an agent identity
#   (AgentIdentity.EnableDisable.All) is deliberately NOT granted.
# - Writes the client secret to $RCP.ProbeSecretFile. Keep that file outside this repo and any synced folder.
# - Starts the Purview audit feed subscriptions so content starts to accumulate (first content can take up to 12 hours).

. "$PSScriptRoot\lib.ps1"
Set-RcpSubscription

$name = 'rcp-probe'
$app = Invoke-Az ad app create --display-name $name --sign-in-audience AzureADMyOrg -o json | ConvertFrom-Json
$sp  = Invoke-Az ad sp create --id $app.appId -o json | ConvertFrom-Json
Write-Host "Created app $name ($($app.appId))"

Write-Host 'Granting read-only roles (needs Privileged Role Administrator or Global Administrator):'
Grant-AllReaderRoles -PrincipalObjectId $sp.id

$secret = Invoke-Az ad app credential reset --id $app.appId --display-name rcp-probe --years 1 --query password -o tsv
$dir = Split-Path $RCP.ProbeSecretFile
New-Item -ItemType Directory -Force $dir | Out-Null
@{ tenant = $RCP.TenantId; clientId = $app.appId; secret = $secret.Trim() } | ConvertTo-Json | Set-Content $RCP.ProbeSecretFile -Encoding utf8
Write-Host "Secret written to $($RCP.ProbeSecretFile) (expires in one year). Do not copy it anywhere else."

# Start the audit feed subscriptions for this app.
Start-Sleep -Seconds 30   # let the role assignments propagate
$tok = (Invoke-RestMethod -Method Post -Uri "https://login.microsoftonline.com/$($RCP.TenantId)/oauth2/v2.0/token" -Body @{
        client_id = $app.appId; client_secret = $secret.Trim(); scope = 'https://manage.office.com/.default'; grant_type = 'client_credentials' }).access_token
foreach ($ct in 'Audit.General', 'Audit.AzureActiveDirectory', 'DLP.All') {
    try {
        Invoke-RestMethod -Method Post -Headers @{ Authorization = "Bearer $tok" } `
            -Uri "https://manage.office.com/api/v1.0/$($RCP.TenantId)/activity/feed/subscriptions/start?contentType=$ct" -Body '' | Out-Null
        Write-Host "  subscription started: $ct"
    } catch { Write-Host "  $ct : $($_.Exception.Message) (a repeat start is harmless)" }
}
