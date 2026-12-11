# Third-party connected platform agent: Amazon Bedrock AgentCore

An optional Stage A step. It puts one third-party platform agent (Amazon Bedrock AgentCore) in the evaluation so you can see what Microsoft Agent 365 shows for an agent that does **not** run on a Microsoft platform. Results from the test tenant are in [`../FINDINGS.md`](../FINDINGS.md).

> **Status of the scripts:** every step was run by hand in the test account and worked. The two scripts automate those steps and were syntax-checked but not yet run end to end, so read them before you run them.

Agent 365 supports these connected platforms (the list in the admin center in November 2026): Amazon Bedrock with AgentCore, Anthropic Claude, Databricks Genie, Google Vertex AI, Oracle Cloud Infrastructure Generative AI, Salesforce Agentforce, ServiceNow, Snowflake AI and UiPath. This folder builds the first one. The connection steps are the same shape for the others.

## What you build

| In AWS | Purpose |
|---|---|
| An AgentCore runtime (`rcp_demo_agent`) running [`server.py`](server.py): no model and no data, instrumented with OpenTelemetry (AWS Distro, [`requirements.txt`](requirements.txt)) | The third-party agent to discover and to produce activity |
| An S3 bucket, an execution role | Code package and runtime identity |
| CloudWatch Transaction Search | Agent 365 reads agent activity through it |
| A **read-only** IAM user (`rcp-agent365-sync`) | The credential Agent 365 uses to sync. No delete rights |

Everything is named `rcp-*` or `rcp_*` and removed by the teardown script.

## Prerequisites

- An AWS account where you can create IAM, S3 and AgentCore resources, in a Region where Bedrock AgentCore is allowed. **Check this first.** An AWS Organizations service control policy can deny `bedrock-agentcore:*` and `bedrock:ListAgents` in some Regions. In the test, three sandbox accounts were blocked in us-east-1; the policy denied every service not on a short list in us-east-1 and us-west-2, and left us-east-2 open. The script runs a read-only list call first and stops with a clear message if it is denied.
- An Agent 365 AI Administrator (or Global Administrator) in the Microsoft 365 admin center.
- AWS CLI v2, signed in (`aws login --profile <name> --region <region>`).

## Steps

1. **Build the AWS side.**
   ```powershell
   .\10-create-agentcore-demo.ps1 -AwsProfile <name> -Region us-east-2
   ```
   It checks access, creates the agent, calls it three times, turns on Transaction Search, creates the read-only user, and writes its access key to `%USERPROFILE%\.rcp\aws-sync-key.json` (owner-only, outside the repo). It never prints the key.
2. **Connect it.** In the Microsoft 365 admin center, go to **Agents > All agents > Manage connected platforms > Add connection**.
   - Platform: **Amazon Bedrock with AgentCore**. Connect to: **Single AWS account**. Region: the one you used (a multi-select list; US East (Ohio) is us-east-2).
   - Sign-in method: **Stored credential**, then paste the access key ID and secret from the key file. (**Workload identity federation** is the recommended keyless option, using a setup script you run in AWS CloudShell. In the test tenant it showed "Keyless sign-in isn't enabled for this connected platform", so the stored credential was used.)
   - Import: **Never** (manual) so a sync only runs when you start it. Select **Connect**. The first sync took about two minutes.
   - Delete the key file afterwards. Agent 365 holds the credential.
3. **Look at the result.** Search **All agents** for `rcp_demo_agent`. Open it: Details, Data & tools, Activity.
4. **Read it the way the control plane does.** The Copilot package catalog (`GET /beta/copilot/admin/catalog/packages`) lists it with `platform = AmazonBedrock`. The viewer shows it in plane 5.
5. **Tear down.** Delete the connection in the admin center, then:
   ```powershell
   .\90-teardown-agentcore-demo.ps1 -AwsProfile <name> -Region us-east-2
   ```

## What to expect

- The agent appears in the registry as **Unmanaged** with platform Amazon Bedrock AgentCore. Owner, Created by and Entra agent ID are empty.
- No Entra agent identity or service principal is created for it.
- Agent 365 only reads from AWS: `GetCallerIdentity`, `ListAgents`, `ListAgentRuntimes`, `ListHarnesses`, `GetAgentRuntime`, and CloudWatch Logs `StartQuery` and `GetQueryResults`. Check it in CloudTrail (event source and user `rcp-agent365-sync`).
- **Activity (what it took).** A plain agent leaves the Activity tab at "No data". Agent 365 reads activity during a sync, with three CloudWatch Logs queries (seen in CloudTrail):
  1. `aws/spans`: every span whose text contains the **runtime ID** (for example `rcp_demo_agent-AbC123`), keeping those whose `runtimes/<id>-<endpoint>` matches.
  2. The runtime log group (`/aws/bedrock-agentcore/runtimes/<id>-DEFAULT`): GenAI message events (`gen_ai.user.message`, `gen_ai.choice`, and similar) that carry the trace IDs found in step 1.
  3. The `spans` log stream of the runtime log group.

  So the agent must (a) run under the AWS OpenTelemetry distribution with `AGENT_OBSERVABILITY_ENABLED=true`, `OTEL_PYTHON_DISTRO=aws_distro` and `OTEL_PYTHON_CONFIGURATOR=aws_configurator`, (b) put the runtime ID in the span resource attributes (`service.name=<id>.DEFAULT`, `aws.log.group.names`, `cloud.resource_id`; setting `OTEL_RESOURCE_ATTRIBUTES` replaces the attributes the runtime would add, so set all of them), (c) tag spans with `session.id` (pass `--runtime-session-id` when invoking), and (d) write GenAI message events with the trace ID. A framework such as Strands does (d) for you; the demo agent writes them itself. Right after a sync the tab changed from "No data" to zeros. The next morning, after another sync, it showed 2 sessions and 0 exceptions with a sessions-over-time chart, so allow time and run a fresh sync (see `../FINDINGS.md`).
- **Blocking the agent in Agent 365 does not stop it in AWS.** With the read-only credential, the runtime stayed `READY` and still answered calls after a block. Containment for a third-party agent needs an action on the AWS side.

## Call the agent from a managed device (optional)

Calling the agent from a device that sits behind your network controls (for example one that runs the Global Secure Access client) produces traffic those controls can see. What the log recorded is in [`../FINDINGS.md`](../FINDINGS.md), "Calling the AgentCore agent from a managed device through Global Secure Access".

1. **Install the AWS CLI v2** on the device (`https://awscli.amazonaws.com/AWSCLIV2.msi`). Check that the file is signed by Amazon Web Services, Inc. before you install it.
2. **Sign in as yourself.** Do not use the read-only sync user: it cannot call the agent.
   ```powershell
   aws login --profile <name> --region <region>
   aws sts get-caller-identity --profile <name> --query Account --output text
   ```
3. **Call it.** The session ID must be at least 33 characters; a new ID is a new session.
   ```powershell
   $arn = aws bedrock-agentcore-control list-agent-runtimes --region <region> --profile <name> `
     --query "agentRuntimes[?agentRuntimeName=='rcp_demo_agent'].agentRuntimeArn | [0]" --output text
   '{"prompt":"hello from a managed device"}' | Set-Content "$env:TEMP\payload.json" -NoNewline -Encoding ascii
   aws bedrock-agentcore invoke-agent-runtime --agent-runtime-arn $arn --runtime-session-id "device-session-0000000000000000001" `
     --content-type application/json --accept application/json --payload "fileb://$env:TEMP\payload.json" "$env:TEMP\out.json" `
     --region <region> --profile <name>
   Get-Content "$env:TEMP\out.json"      # {"response":"demo agent: N words", ...}
   ```
4. **If the CLI says `SSL validation failed ... self-signed certificate in certificate chain`**, the network is re-signing HTTPS traffic (TLS inspection) with a root the CLI does not know. Windows trusts it; the CLI keeps its own list of authorities. Add the root to a copy of that list and point the CLI at the copy. Run this once, as an administrator. The subject is the root named in your inspection policy (for Global Secure Access, `Microsoft Entra TLS Inspection Root CA`):
   ```powershell
   $cli    = 'C:\Program Files\Amazon\AWSCLIV2\awscli\botocore\cacert.pem'
   $bundle = 'C:\ProgramData\Amazon\aws-ca-bundle-gsa.pem'
   $roots  = Get-ChildItem Cert:\LocalMachine\Root | Where-Object Subject -match 'Microsoft Entra TLS Inspection Root CA' | Sort-Object Thumbprint -Unique
   if (-not $roots) { throw 'The inspection root is not in the machine Trusted Root store.' }
   $text = [IO.File]::ReadAllText($cli); if (-not $text.EndsWith("`n")) { $text += "`n" }
   foreach ($c in $roots) {
       $b64 = [Convert]::ToBase64String($c.RawData, 'InsertLineBreaks') -replace "`r`n", "`n"
       $text += "-----BEGIN CERTIFICATE-----`n$b64`n-----END CERTIFICATE-----`n"
   }
   [IO.File]::WriteAllText($bundle, $text, [Text.Encoding]::ASCII)
   [Environment]::SetEnvironmentVariable('AWS_CA_BUNDLE', $bundle, 'Machine')   # new sessions; in an open window also set $env:AWS_CA_BUNDLE
   ```
   Check it: `aws sts get-caller-identity --no-sign-request --region <region>` should now answer `MissingAuthenticationToken` (the handshake passed) instead of the SSL error. Do not use `--no-verify-ssl`: it turns certificate checking off. Rebuild the file after a CLI upgrade or if the inspection root is replaced.

## Safety

- Use a test AWS account. The IAM user is read-only by design; do not add delete rights unless you want Agent 365 to be able to delete the agent when an administrator asks it to.
- The access key is a secret. The script keeps it out of the repo and the console. Delete the key file after use and the IAM user at the end.
