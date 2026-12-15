# Removes everything 10-create-agentcore-demo.ps1 created, in your AWS account. Asks before it deletes.
# Delete the connection in the Microsoft 365 admin center first (Agents > All agents > Manage connected platforms),
# then run this. Usage: .\90-teardown-agentcore-demo.ps1 -AwsProfile <name> -Region us-east-2   (add -Force to skip the prompt)
param(
    [Parameter(Mandatory)][string]$AwsProfile,
    [string]$Region = 'us-east-2',
    [string]$AgentName = 'rcp_demo_agent',
    [string]$KeyFile = "$env:USERPROFILE\.rcp\aws-sync-key.json",
    [switch]$Force
)
$ErrorActionPreference = 'Continue'
$env:AWS_PROFILE = $AwsProfile
$env:AWS_DEFAULT_REGION = $Region
function Aws { $out = & aws @args 2>&1; if ($LASTEXITCODE -ne 0) { Write-Host "  (skipped: $(($out | Out-String).Trim().Split("`n")[0]))" } else { $out } }

$acct = (& aws sts get-caller-identity --query Account --output text 2>&1).Trim()
if ($acct -notmatch '^\d{12}$') { throw "AWS CLI is not signed in: $acct" }
$bucket = "rcp-agentcore-code-$acct-$($Region -replace '-', '')"
Write-Host "This removes, in the account ending $($acct.Substring(8)) ($Region):"
Write-Host "  AgentCore runtime $AgentName, IAM user rcp-agent365-sync and its keys, role rcp-agentcore-exec-role, bucket $bucket,"
Write-Host "  log groups for the runtime, the Transaction Search log resource policy (and sets trace destination back to X-Ray)."
if (-not $Force) { if ((Read-Host 'Type the account ID to confirm') -ne $acct) { Write-Host 'Cancelled.'; return } }

Write-Host 'Runtime'
$rid = (Aws bedrock-agentcore-control list-agent-runtimes --query "agentRuntimes[?agentRuntimeName=='$AgentName'].agentRuntimeId" --output text)
foreach ($id in ($rid -split '\s+' | Where-Object { $_ })) { Aws bedrock-agentcore-control delete-agent-runtime --agent-runtime-id $id | Out-Null; Write-Host "  deleted $id" }

Write-Host 'IAM user'
foreach ($k in ((Aws iam list-access-keys --user-name rcp-agent365-sync --query 'AccessKeyMetadata[].AccessKeyId' --output text) -split '\s+' | Where-Object { $_ })) { Aws iam delete-access-key --user-name rcp-agent365-sync --access-key-id $k | Out-Null }
Aws iam delete-user-policy --user-name rcp-agent365-sync --policy-name rcp-agent365-readonly | Out-Null
Aws iam delete-user --user-name rcp-agent365-sync | Out-Null

Write-Host 'Role'
Aws iam delete-role-policy --role-name rcp-agentcore-exec-role --policy-name rcp-agentcore-exec | Out-Null
Aws iam delete-role --role-name rcp-agentcore-exec-role | Out-Null

Write-Host 'Bucket'
Aws s3 rb "s3://$bucket" --force | Out-Null

Write-Host 'Logs and Transaction Search'
foreach ($lg in ((Aws logs describe-log-groups --log-group-name-prefix /aws/bedrock-agentcore/runtimes/$AgentName --query 'logGroups[].logGroupName' --output text) -split '\s+' | Where-Object { $_ })) { Aws logs delete-log-group --log-group-name $lg | Out-Null }
Aws logs delete-resource-policy --policy-name rcp-TransactionSearchXRayAccess | Out-Null
Aws xray update-trace-segment-destination --destination XRay | Out-Null

Remove-Item $KeyFile -ErrorAction SilentlyContinue
Write-Host 'Done. The log groups aws/spans and /aws/application-signals/data are left in place (shared, empty of cost); delete them yourself if you want.'
