# Stage A, optional step: add a third-party connected-platform agent (Amazon Bedrock AgentCore) to the evaluation.
# Creates in YOUR AWS account: one S3 bucket (code), one execution role, one AgentCore runtime (a stdlib-only demo
# agent), CloudWatch Transaction Search, and a READ-ONLY IAM user that Microsoft Agent 365 uses to sync.
# Everything is named rcp-* / rcp_*. Remove it all with 90-teardown-agentcore-demo.ps1.
#
# Before you run it:
#  - Sign in so the AWS CLI works:  aws login --profile <name> --region <region>
#  - Use a Region your organization allows for Bedrock AgentCore. A service control policy can deny AgentCore in some
#    Regions (the script stops with a clear message if it does). AgentCore is available in us-east-1, us-east-2, us-west-2.
#  - Windows PowerShell 5.1 or PowerShell 7, AWS CLI v2.
#
# It does NOT print or store the access key in this repo. The key is written to -KeyFile (outside the repo) with
# owner-only access. Paste it once into the Microsoft 365 admin center, then delete the file.
param(
    [Parameter(Mandatory)][string]$AwsProfile,
    [string]$Region = 'us-east-2',
    [string]$AgentName = 'rcp_demo_agent',
    [string]$KeyFile = "$env:USERPROFILE\.rcp\aws-sync-key.json",
    [string]$WorkDir = "$env:TEMP\rcp-agentcore"
)
$ErrorActionPreference = 'Stop'
$env:AWS_PROFILE = $AwsProfile
$env:AWS_DEFAULT_REGION = $Region

function Aws { $out = & aws @args 2>&1; if ($LASTEXITCODE -ne 0) { throw "aws $($args -join ' ') failed:`n$out" }; return $out }

Write-Host "1/8 Check the account and that AgentCore is allowed in $Region"
$acct = (Aws sts get-caller-identity --query Account --output text).Trim()
Write-Host "  account ending $($acct.Substring($acct.Length - 4))"
try { Aws bedrock-agentcore-control list-agent-runtimes --output json | Out-Null }
catch {
    if ("$_" -match 'explicit deny in a service control policy') {
        throw "An AWS Organizations service control policy denies Bedrock AgentCore in $Region for this account. Pick a Region the policy allows, or ask the organization owner to allow bedrock-agentcore. Nothing was created."
    }
    throw
}

New-Item -ItemType Directory $WorkDir -Force | Out-Null
$bucket = "rcp-agentcore-code-$acct-$($Region -replace '-', '')"
$role = 'rcp-agentcore-exec-role'
$created = New-Object System.Collections.ArrayList

Write-Host '2/8 Package the agent (code + OpenTelemetry for Linux ARM64, Python 3.13) and upload it'
# AgentCore Runtime runs on Linux ARM64, so download wheels for that platform, not for this PC.
# If your pip points at a private feed that lacks a very new dependency, pin versions in requirements.txt; do not bypass the feed.
Remove-Item "$WorkDir\pkg" -Recurse -Force -ErrorAction SilentlyContinue
& python -m pip install --quiet --platform manylinux2014_aarch64 --platform manylinux_2_28_aarch64 --python-version 3.13 --implementation cp `
    --only-binary=:all: --target "$WorkDir\pkg" -r "$PSScriptRoot\requirements.txt"
if ($LASTEXITCODE -ne 0) { throw 'pip could not download the OpenTelemetry packages for Linux ARM64. See the message above.' }
Copy-Item "$PSScriptRoot\server.py" "$WorkDir\pkg\server.py" -Force
Remove-Item "$WorkDir\code.zip" -ErrorAction SilentlyContinue
& python -c "import os,sys,zipfile; d=sys.argv[1]; z=zipfile.ZipFile(sys.argv[2],'w',zipfile.ZIP_DEFLATED); [z.write(os.path.join(r,f),os.path.relpath(os.path.join(r,f),d)) for r,ds,fs in os.walk(d) if '__pycache__' not in r for f in fs]; z.close()" "$WorkDir\pkg" "$WorkDir\code.zip"
$loc = if ($Region -eq 'us-east-1') { @() } else { @('--create-bucket-configuration', "LocationConstraint=$Region") }
Aws s3api create-bucket --bucket $bucket @loc --output json | Out-Null
Aws s3api put-public-access-block --bucket $bucket --public-access-block-configuration BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true | Out-Null
Aws s3 cp "$WorkDir\code.zip" "s3://$bucket/rcp-demo/code.zip" | Out-Null

Write-Host '3/8 Execution role for the runtime'
$trust = @{ Version = '2012-10-17'; Statement = @(@{ Effect = 'Allow'; Principal = @{ Service = 'bedrock-agentcore.amazonaws.com' }; Action = 'sts:AssumeRole'
    Condition = @{ StringEquals = @{ 'aws:SourceAccount' = $acct }; ArnLike = @{ 'aws:SourceArn' = "arn:aws:bedrock-agentcore:${Region}:${acct}:*" } } }) } | ConvertTo-Json -Depth 8 -Compress
$perm = @{ Version = '2012-10-17'; Statement = @(
    @{ Effect = 'Allow'; Action = @('logs:CreateLogGroup', 'logs:CreateLogStream', 'logs:PutLogEvents', 'logs:DescribeLogStreams'); Resource = "arn:aws:logs:${Region}:${acct}:log-group:/aws/bedrock-agentcore/runtimes/*" },
    @{ Effect = 'Allow'; Action = 'logs:DescribeLogGroups'; Resource = '*' },
    @{ Effect = 'Allow'; Action = @('xray:PutTraceSegments', 'xray:PutTelemetryRecords', 'xray:GetSamplingRules', 'xray:GetSamplingTargets'); Resource = '*' },
    @{ Effect = 'Allow'; Action = 's3:GetObject'; Resource = "arn:aws:s3:::$bucket/*" }) } | ConvertTo-Json -Depth 8 -Compress
Set-Content "$WorkDir\trust.json" $trust -Encoding ascii; Set-Content "$WorkDir\perm.json" $perm -Encoding ascii
Aws iam create-role --role-name $role --assume-role-policy-document "file://$WorkDir\trust.json" --query Role.Arn --output text | Out-Null
Aws iam put-role-policy --role-name $role --policy-name rcp-agentcore-exec --policy-document "file://$WorkDir\perm.json" | Out-Null
Start-Sleep -Seconds 12

Write-Host "4/8 Create the AgentCore runtime $AgentName"
$art = @{ codeConfiguration = @{ code = @{ s3 = @{ bucket = $bucket; prefix = 'rcp-demo/code.zip' } }; runtime = 'PYTHON_3_13'; entryPoint = @('server.py') } } | ConvertTo-Json -Depth 8 -Compress
Set-Content "$WorkDir\artifact.json" $art -Encoding ascii
$rt = Aws bedrock-agentcore-control create-agent-runtime --agent-runtime-name $AgentName --agent-runtime-artifact "file://$WorkDir\artifact.json" `
    --role-arn "arn:aws:iam::${acct}:role/$role" --network-configuration networkMode=PUBLIC --protocol-configuration serverProtocol=HTTP `
    --description 'Demo agent for the Agent 365 connected-platform test' --output json | ConvertFrom-Json
for ($i = 0; $i -lt 20; $i++) {
    $s = (Aws bedrock-agentcore-control get-agent-runtime --agent-runtime-id $rt.agentRuntimeId --query status --output text).Trim()
    if ($s -eq 'READY') { break }; if ($s -match 'FAILED') { throw "Runtime failed: $s" }; Start-Sleep -Seconds 10
}
Write-Host "  $($rt.agentRuntimeId): $s"

Write-Host '4b/8 Turn on OpenTelemetry. The runtime ID must be in the span attributes: Agent 365 finds an agent''s activity by searching aws/spans for it.'
$rid = $rt.agentRuntimeId
$otelEnv = @{ AGENT_OBSERVABILITY_ENABLED = 'true'; OTEL_PYTHON_DISTRO = 'aws_distro'; OTEL_PYTHON_CONFIGURATOR = 'aws_configurator'
    OTEL_EXPORTER_OTLP_PROTOCOL = 'http/protobuf'; OTEL_TRACES_EXPORTER = 'otlp'
    OTEL_RESOURCE_ATTRIBUTES = "service.name=$rid.DEFAULT,aws.log.group.names=/aws/bedrock-agentcore/runtimes/$rid-DEFAULT,cloud.resource_id=$($rt.agentRuntimeArn),cloud.platform=aws_bedrock_agentcore" } | ConvertTo-Json -Compress
Set-Content "$WorkDir\env.json" $otelEnv -Encoding ascii
Aws bedrock-agentcore-control update-agent-runtime --agent-runtime-id $rid --agent-runtime-artifact "file://$WorkDir\artifact.json" `
    --role-arn "arn:aws:iam::${acct}:role/$role" --network-configuration networkMode=PUBLIC --protocol-configuration serverProtocol=HTTP `
    --environment-variables "file://$WorkDir\env.json" --output json | Out-Null
for ($i = 0; $i -lt 20; $i++) {
    Start-Sleep -Seconds 10
    $s = (Aws bedrock-agentcore-control get-agent-runtime --agent-runtime-id $rid --query status --output text).Trim()
    if ($s -eq 'READY') { break }; if ($s -match 'FAILED') { throw "Runtime failed: $s" }
}

Write-Host '5/8 Call it across three sessions (sessions are what the Agent 365 Activity tab counts)'
$n = 0
foreach ($sid in 'rcp-session-alpha-0000000000000000001', 'rcp-session-bravo-0000000000000000002', 'rcp-session-charlie-00000000000000003') {
    for ($c = 1; $c -le 2; $c++) {
        $n++
        [IO.File]::WriteAllText("$WorkDir\payload.json", (@{ prompt = "summarize the quarterly report, call $c" } | ConvertTo-Json -Compress))
        $code = Aws bedrock-agentcore invoke-agent-runtime --agent-runtime-arn $rt.agentRuntimeArn --runtime-session-id $sid --content-type application/json --accept application/json `
            --payload "fileb://$WorkDir\payload.json" "$WorkDir\out$n.json" --query statusCode --output text
        Write-Host "  call $n ($sid) -> $($code.Trim())"
    }
}

Write-Host '6/8 CloudWatch Transaction Search (Agent 365 reads agent activity from it)'
$rp = @{ Version = '2012-10-17'; Statement = @(@{ Sid = 'TransactionSearchXRayAccess'; Effect = 'Allow'; Principal = @{ Service = 'xray.amazonaws.com' }; Action = 'logs:PutLogEvents'
    Resource = @("arn:aws:logs:${Region}:${acct}:log-group:aws/spans:*", "arn:aws:logs:${Region}:${acct}:log-group:/aws/application-signals/data:*")
    Condition = @{ ArnLike = @{ 'aws:SourceArn' = "arn:aws:xray:${Region}:${acct}:*" }; StringEquals = @{ 'aws:SourceAccount' = $acct } } }) } | ConvertTo-Json -Depth 8 -Compress
Set-Content "$WorkDir\xraypol.json" $rp -Encoding ascii
Aws logs put-resource-policy --policy-name rcp-TransactionSearchXRayAccess --policy-document "file://$WorkDir\xraypol.json" | Out-Null
Aws xray update-trace-segment-destination --destination CloudWatchLogs | Out-Null

Write-Host '7/8 Read-only IAM user for Agent 365 (the permissions the Learn page lists; no delete rights)'
$pol = @{ Version = '2012-10-17'; Statement = @(
    @{ Sid = 'Sync'; Effect = 'Allow'; Action = @('bedrock-agentcore:ListHarnesses', 'bedrock-agentcore:GetHarness', 'bedrock-agentcore:ListAgentRuntimes', 'bedrock-agentcore:GetAgentRuntime', 'bedrock:ListAgents', 'bedrock:GetAgent', 'ec2:DescribeRegions'); Resource = '*' },
    @{ Sid = 'Activity'; Effect = 'Allow'; Action = @('logs:StartQuery', 'logs:GetQueryResults', 'logs:DescribeLogGroups'); Resource = '*' },
    @{ Sid = 'Tools'; Effect = 'Allow'; Action = @('bedrock-agentcore:GetGateway', 'bedrock-agentcore:ListGatewayTargets', 'bedrock-agentcore:GetGatewayTarget'); Resource = '*' }) } | ConvertTo-Json -Depth 8 -Compress
Set-Content "$WorkDir\syncpol.json" $pol -Encoding ascii
Aws iam create-user --user-name rcp-agent365-sync | Out-Null
Aws iam put-user-policy --user-name rcp-agent365-sync --policy-name rcp-agent365-readonly --policy-document "file://$WorkDir\syncpol.json" | Out-Null

Write-Host '8/8 Access key (written to a locked file, not shown)'
$k = (Aws iam create-access-key --user-name rcp-agent365-sync --output json) | ConvertFrom-Json
New-Item -ItemType Directory (Split-Path $KeyFile) -Force | Out-Null
@{ id = $k.AccessKey.AccessKeyId; secret = $k.AccessKey.SecretAccessKey } | ConvertTo-Json | Set-Content $KeyFile -Encoding ascii
& icacls $KeyFile /inheritance:r /grant:r "$($env:USERNAME):(R,W,D)" | Out-Null

@{ account = $acct; region = $Region; bucket = $bucket; role = $role; runtimeId = $rt.agentRuntimeId; user = 'rcp-agent365-sync' } |
    ConvertTo-Json | Set-Content "$WorkDir\manifest.json"
Write-Host @"

Done. Next, in the Microsoft 365 admin center (Agents > All agents > Manage connected platforms > Add connection):
  Platform: Amazon Bedrock with AgentCore   Connect to: Single AWS account   Region: the one you used
  Sign-in method: Stored credential         Paste the key from $KeyFile (then delete that file)
Then Sync. The agent appears in the registry as '$AgentName', platform Amazon Bedrock AgentCore.
Tear down with: .\90-teardown-agentcore-demo.ps1 -AwsProfile $AwsProfile -Region $Region
"@
