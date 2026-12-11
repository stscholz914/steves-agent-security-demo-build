# Build it with Scout: copy-paste prompts

These prompts let an AI agent such as **Microsoft Scout** (or any agent that can run commands and drive a browser) do the work in [`README.md`](README.md) for you: create an OTLP-enabled Application Insights resource, grant Agent 365 permission to write to it, set up the sync in the Microsoft 365 admin center, and optionally fan the same data out to an Event Hub. You stay in charge of the things only a human can do: **signing in, approving MFA or passkey prompts, and confirming anything that creates billable resources or changes tenant-wide settings.**

> **Safety rules that apply to every prompt below**
> - Use a **lab or evaluation tenant**, not production, the first time you build this.
> - **Never paste secrets, connection strings or tokens into the chat.**
> - Ask Scout to **verify each step with a real command or portal check and show you the output**, not just report success.
> - Ask Scout to **stop and confirm before creating billable resources** (Application Insights, Log Analytics, Event Hub namespace) and before granting any role assignment.
> - Replace every placeholder (`<ANGLE_BRACKETS>`) before you send a prompt. The values are described in the guide's prerequisites and step 4.

**Before you start:** give Scout the guide so it can follow the exact sequence and constraints. Download this repository, or point Scout at `agent365-observability-eventhub-demo/README.md`.

**What Scout will need from you during the build**
- An **Azure CLI** sign-in to the right tenant and subscription.
- A browser sign-in to the **Azure portal**, because creating an Application Insights resource with OTLP support is a portal-only step (no CLI flag exists for it yet).
- A browser sign-in to **admin.cloud.microsoft** as a Global Administrator (or the least-privileged role your tenant allows) to set up the sync itself.

---

## 1. The one-prompt version (build everything)

Start a new Scout chat in an empty folder, substitute the `<ANGLE_BRACKET>` values, and send.

````markdown
You are building a demo of Microsoft Agent 365's "Agent activity sync" feature:
streaming agent activity (OpenTelemetry traces) from Microsoft Agent 365 into an
Application Insights resource I own, and then fanning that same data out to an
Event Hub for downstream consumers.

## Environment
- Entra tenant: <TENANT_DOMAIN> (tenant ID <TENANT_ID>)
- Azure subscription: <SUBSCRIPTION_ID>
- Resource group: <RESOURCE_GROUP>
- Region: <REGION>
- Application Insights resource name: <APP_INSIGHTS_NAME>
- Event Hub namespace: <EVENTHUB_NAMESPACE>, Event Hub: <EVENTHUB_NAME>
  (create new, or reuse if these already exist)

## Hard constraints — do not attempt to work around these
1. OTLP support on Application Insights can only be turned on AT CREATION TIME.
   There is no "enable later" option. If an existing resource without it is
   found, create a NEW one with OTLP support on rather than trying to modify
   the existing one.
2. The traces endpoint Agent 365 needs is the literal URL from the resource's
   "OTLP connection info" panel on its Overview page (ends in
   /streams/Microsoft-OTLP-Traces/otlp/v1/traces). Do not hand-construct a
   different stream name from generic OpenTelemetry Collector documentation —
   those use different stream names and will not work for this feature.
3. The role assignment Agent 365 needs is on the DATA COLLECTION RULE in the
   auto-created managed resource group (named like
   ai_<app-insights-name>_<guid>_managed), not on the Application Insights
   resource itself. Grant "Monitoring Metrics Publisher" there to the
   Agent365Observability service principal (may show as "maven-prod").
4. "Test connection" in the Microsoft 365 admin center checks endpoint
   reachability, not full authorisation — it can pass even if the role
   assignment above is missing. Do not treat a passing test as proof data will
   actually arrive; check Application Insights itself a few minutes later.
5. Creating the Application Insights resource with OTLP support must be done
   in the Azure portal (no CLI flag exists for this yet). Everything else
   (role assignments, Event Hub, diagnostic settings) can be done via Azure CLI.

## Tasks
1. In the Azure portal, create an Application Insights resource named
   <APP_INSIGHTS_NAME> in <RESOURCE_GROUP> / <REGION> with OTLP support = On.
   Reuse an existing Log Analytics workspace and Azure Monitor workspace if I
   have ones I want this data to land in; otherwise let it create new ones.
2. Open the resource's Overview > OTLP connection info and copy the literal
   Traces Endpoint URL.
3. Find the Data Collection Rule in the managed resource group, and grant the
   Agent365Observability (or maven-prod) service principal the "Monitoring
   Metrics Publisher" role on it via `az role assignment create`.
4. In admin.cloud.microsoft > Agents > Settings > Agent activity sync, select
   Set up storage, name it, paste the traces endpoint, select Test connection,
   and confirm it reports success before saving.
5. Create (or reuse) an Event Hub namespace and Event Hub, then create a
   diagnostic setting on the Application Insights resource streaming the
   AppRequests, AppDependencies, AppTraces, AppExceptions, AppEvents and
   OTelResources log categories to that Event Hub.
6. If I tell you about a specific downstream consumer (an app or service with
   a managed identity) that needs to read the Event Hub, grant it "Azure Event
   Hubs Data Receiver" on the namespace — but confirm the exact identity with
   me first rather than guessing.
7. Verify end to end: confirm the sync shows a non-dash "Most recent activity"
   timestamp, run an OTelSpans Kusto query against the Log Analytics workspace
   and show me real rows, and check the Event Hub namespace's Incoming
   Messages metric is non-zero. Show me the actual command output or
   screenshot for each, not just "it should be working."

Stop and ask me before creating any billable resource, and before any role
assignment whose target principal you are not certain about.
````

---

## 2. Step-by-step prompts

Use these if you would rather go one stage at a time, or need to repeat a single stage later (for example, re-running just the Event Hub fan-out against a different downstream consumer).

### Stage 1 — Create the Application Insights resource (portal)

```markdown
Open the Azure portal and start creating a new Application Insights resource
named <APP_INSIGHTS_NAME> in subscription <SUBSCRIPTION_ID>, resource group
<RESOURCE_GROUP>, region <REGION>. Set OTLP support to On. For the workspace
details, use existing Log Analytics workspace <LOG_ANALYTICS_WORKSPACE_NAME>
and existing Azure Monitor workspace <AZURE_MONITOR_WORKSPACE_NAME> if they
exist in this resource group — otherwise let it create new managed workspaces.
Show me the Review + create summary before you click Create, and confirm with
me first since this creates a billable resource that cannot be moved between
resource groups afterwards.
```

### Stage 2 — Copy the traces endpoint and confirm OTLP is on

```markdown
Once <APP_INSIGHTS_NAME> finishes deploying, open its Overview page and look
for "OTLP connection info". If it is not there, OTLP support was not enabled —
tell me and do not proceed; we will need to delete and recreate it. If it is
there, click to view it and get me the literal Traces Endpoint URL (it should
end in /streams/Microsoft-OTLP-Traces/otlp/v1/traces).
```

### Stage 3 — Grant Agent 365 the role it needs on the data collection rule

```markdown
Find the Data Collection Rule that Application Insights auto-created for
<APP_INSIGHTS_NAME> (it lives in a managed resource group named like
ai_<APP_INSIGHTS_NAME>_<guid>_managed, resource named
managed-<APP_INSIGHTS_NAME>-dcr). Find the service principal named
"Agent365Observability" (try "maven-prod" too if that name is not found) via
`az ad sp list --display-name`, and grant it the "Monitoring Metrics
Publisher" role scoped to that Data Collection Rule's resource ID. Show me the
role assignment that was created.
```

### Stage 4 — Set up the sync in the Microsoft 365 admin center

```markdown
Open admin.cloud.microsoft, go to Agents > Settings > Agent activity sync, and
select Set up storage. Name the sync "<SYNC_NAME>" and paste in the traces
endpoint from Stage 2. Select Test connection and tell me exactly what message
it shows — do not save until you have shown me that message. If it fails,
check whether 10 minutes have passed since the role assignment in Stage 3 and
suggest retrying before assuming something else is wrong.
```

### Stage 5 — Fan the data out to an Event Hub

```markdown
Create an Event Hub namespace <EVENTHUB_NAMESPACE> and Event Hub
<EVENTHUB_NAME> in <RESOURCE_GROUP> / <REGION> if they do not already exist.
List the diagnostic-settings categories available on the <APP_INSIGHTS_NAME>
Application Insights resource, then create a diagnostic setting named
"<DIAGNOSTIC_SETTING_NAME>" on that resource streaming the AppRequests,
AppDependencies, AppTraces, AppExceptions, AppEvents and OTelResources
categories to <EVENTHUB_NAME> using the namespace's RootManageSharedAccessKey
authorization rule. Show me the diagnostic setting that was created.
```

### Stage 6 — Grant a downstream consumer access (only if you have one)

```markdown
<CONSUMER_APP_NAME> (managed identity object ID <CONSUMER_IDENTITY_OBJECT_ID>)
needs to read from the <EVENTHUB_NAMESPACE> Event Hub namespace. Check whether
it already has a role assignment on that namespace. If not, grant it "Azure
Event Hubs Data Receiver" scoped to the namespace, and tell me this only grants
read permission — it does not by itself make the consumer start consuming;
that depends on its own code pointing at the right Event Hub and consumer
group.
```

### Stage 7 — Verify end to end

```markdown
Confirm the full pipeline is working:
1. In admin.cloud.microsoft > Agents > Settings > Agent activity sync, check
   whether the sync's "Most recent activity" column shows a real timestamp
   instead of a dash.
2. Run `OTelSpans | where TimeGenerated > ago(1h) | take 20` against the Log
   Analytics workspace behind <APP_INSIGHTS_NAME> and show me actual rows, not
   just "the query ran".
3. Check the <EVENTHUB_NAMESPACE> namespace's Incoming Messages metric for
   the last hour and tell me the actual number.
If any of these show no data after waiting 10 minutes since the role
assignment in Stage 3, walk through the troubleshooting table in the guide
rather than re-trying the same step blindly.
```

---

## 3. Troubleshooting prompts

```markdown
Agent activity sync's Test connection failed. Re-copy the traces endpoint
from <APP_INSIGHTS_NAME>'s OTLP connection info (it may have changed if the
resource was recreated), confirm the Monitoring Metrics Publisher role
assignment still exists on the Data Collection Rule (not the Application
Insights resource), and retry. Show me the role assignment list for the DCR
as evidence either way.
```

```markdown
The sync shows Success and a recent timestamp but I don't see expected data in
Application Insights Search. Check whether any Conditions are configured on
the sync that might be excluding the agents I expect to see, and show me the
exact condition values if so.
```

```markdown
Data is reaching the Log Analytics workspace but the Event Hub's Incoming
Messages metric is flat. Show me the diagnostic setting's configuration
(`az monitor diagnostic-settings list --resource <APP_INSIGHTS_RESOURCE_ID>`)
and confirm it is enabled, targets the right Event Hub, and lists the log
categories I expect.
```

---

## 4. Tear-down prompt

```markdown
Tear down the Agent 365 observability + Event Hub demo:
1. Delete the diagnostic setting "<DIAGNOSTIC_SETTING_NAME>" from
   <APP_INSIGHTS_NAME>.
2. Delete the Event Hub <EVENTHUB_NAME> and, if nothing else uses it, the
   namespace <EVENTHUB_NAMESPACE>.
3. Tell me to go delete the sync myself in admin.cloud.microsoft > Agents >
   Settings > Agent activity sync (this cannot be done via CLI).
4. Delete the Application Insights resource <APP_INSIGHTS_NAME> (this also
   removes its auto-created managed Data Collection Rule and Endpoint).
Show me what was deleted and confirm nothing else in the resource group
depended on these resources before you delete the namespace.
```
