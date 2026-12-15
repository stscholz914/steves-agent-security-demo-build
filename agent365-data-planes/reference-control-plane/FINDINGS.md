# Findings from building Stage A

What was learned building and running the [Reference Control Plane](README.md) against a Microsoft-provisioned **dev/test tenant** in November 2026. Everything here is from a test tenant with test agents. Several features are in Preview, so treat these as observations to re-check, not commitments. Items marked **Product question** are worth asking the Microsoft product group in writing.

## Result at a glance

| Plane | Result | Evidence |
|---|---|---|
| 1 Entra Agent ID | **Proven delivering** | About 22 records reached the Event Hub within minutes of creating an agent: blueprint audit events (add application, add sponsor, add service principal, delegated grants, consent) and sign-ins. |
| 2 Agent 365 observability | **Proven for sample agents through the Purview feed; our own agent's spans are Stage C** | Spans (`InferenceCall`, `ExecuteToolBySDK`) arrive through the Purview audit feed for the tenant's existing agents. Our own Application Insights received no span, and the CLI consents the agent to a Microsoft-hosted **Observability API**, so do not promise a customer-owned destination. A registered agent only produces spans once it runs under the SDK, which is Stage C. |
| 3 Defender XDR | **Proven delivering, including `AlertInfo`** | `DeviceEvents`, `AlertInfo` and `AlertEvidence` (with the AI agent entity) all arrive for a fresh prompt-injection test, about 2.5 to 3 minutes after the event on 16 Nov (47 seconds in an earlier run). `BehaviorInfo` and `BehaviorEntities` are not produced by AI runtime protection in this tenant. |
| 4 Purview | **Delivering for the tenant; nothing yet names our own agent** | Subscriptions enabled, audit records for other agents and tenant activity arrive and are filtered. No record names our own agent, because it has not run under the SDK yet (Stage C). |
| 5 Registry | **Partly working** | Agent identities and the Copilot package catalog read with application roles. `agentRegistry` returned HTTP 502; the Copilot package catalog (the documented Agent 365 registry API) lists every agent, so the viewer reads it instead. |

**Stage A verdict (16 Nov): complete.** The gate was to know which planes deliver, with which fields, and which identifiers match. All five are answered, and a third-party connected platform agent (Amazon Bedrock AgentCore) was added: it reaches the registry but has no Entra identity and no Defender or Purview records. What remains is Stage C work: our own agent's spans and Purview records.

## Tenant readiness (read-only check)

| Question | Answer |
|---|---|
| Are Agent 365 licenses present? | Yes. A Microsoft 365 E7 SKU (without Teams) included Agent 365, audit for agents, Conditional Access and ID Protection for agents, Defender for AI, and the Purview plans (DLP, eDiscovery, Communication Compliance, Insider Risk, Compliance Manager, Information Protection). |
| Is the tenant already populated? | Yes. A dev/test tenant often ships with about 30 sample agent identities (mostly Copilot Studio) and several agent blueprints. None of them is yours. Decide up front whether to show them, and label them as samples if you do. |
| Existing diagnostic export | One existing Entra setting sent 14 categories to a shared Log Analytics workspace, with **no Event Hub target**. `RiskyAgents` and `AgentRiskEvents` existed but were off. Create a **second** setting for your own hub rather than editing the shared one. |
| Existing Event Hubs | The only namespace sat in a Microsoft-managed resource group. Do not use it. Create your own. |
| Azure policy | Only default Defender for Cloud assignments, no deny policies. Nothing blocked the landing zone. |
| Defender Streaming API and Purview subscription | Not checkable from the Azure CLI. Needs the Defender portal and an app with `ActivityFeed.Read`. |

## Plane by plane

### Plane 1: Entra

- Audit records carry `agentType`. Sign-in records carry an `agent` object with `agentType` and `agentSubjectType` (value `notAgentic` for ordinary sign-ins).
- **There is no separate "agent sign-in" log category.** Agent sign-ins appear to travel inside the existing sign-in categories.
- `correlationId` appears on both audit and sign-in records, which makes it a join candidate.
- **Product question:** where do `agentSignIn` events land, and what do `RiskyAgents` and `AgentRiskEvents` contain?

### Plane 2: Agent 365 observability

- `a365 setup` consented the agent to `Agent365.Observability.OtelWrite` on an Observability API. The data-planes document had assumed a customer-owned Application Insights target. **Do not promise Application Insights until a product answer confirms it.**
- A Microsoft sample Application Insights resource in the tenant held traces and requests but no dependencies and no GenAI spans.
- **Through Purview:** the Management Activity API (`Audit.General`) returned records with `Workload = Agent365` and operations `InferenceCall`, `ExecuteToolBySDK` and `AISpanOutput`, plus `CopilotInteraction` for Copilot. Fields include `AgentId`, `AgentBlueprintId`, `AgentPlatform`, `TraceId`, `OpId`, `ParentId`, `SessionIdentity` and `ToolName`. They came from sample agents already in the tenant, which makes this real data, not a test.
- **Content risk.** `ExecuteToolBySDK` records include tool names and descriptions, and some sample agents have tools with credential-sounding names. Decide on prompt and response content controls before you show these records anywhere.
- **Design implication:** execution data may reach you in two places (an Application Insights path if confirmed, and the Purview audit feed). Keep overlapping records until your rules are proven. The Purview feed may be the more reliable export for plane 2 until the other path is confirmed.
- **Product questions:** which destination do SDK agents write to; do those tables support data export; what is the GenAI attribute schema; can prompt and response content be excluded.

### Plane 3: Defender XDR

- Envelope: `time`, `tenantId`, `operationName`, `category` (`AdvancedHunting-<Table>`), `_TimeReceivedBySvc`, and the event in `properties`. This matched the data-planes document.
- The runtime-protection block appears as a `DeviceEvents` record with `ActionType = AntivirusDetection` and `AdditionalFields.ThreatName = Trojan:AIMCP/PromptInjection.A!Hook`. A consumer can detect it today without waiting for `BehaviorInfo`.
- Tables that were not seen in the first run: `AlertInfo`, `AlertEvidence`, `BehaviorInfo`, `BehaviorEntities`, `CloudAppEvents`, and any agent table. They were not ticked in the streaming setting.
- **Volume warning:** the Device tables produced roughly 75 events a minute from one idle VM, 45% of them registry events. At scale this is the cost driver.
- **Product questions:** which tables are streamable versus hunting-only; what `BehaviorInfo` values appear for runtime protection audit and block events; whether a matching alert fires.
- **After the streaming setting was edited to stream every table**, `AlertEvidence` arrived. Each AI prompt-injection test produced three alerts ("Suspicious AI prompt injection blocked", "'PromptInjection' malware was prevented", "An active 'PromptInjection' malware was detected") with evidence entities for the device, user, process, Azure VM and an **AI agent** (hosting platform `Local`, agent type `LocalAgent`, name Claude Code, vendor Anthropic). `AlertInfo`, `BehaviorInfo`, `BehaviorEntities` and `CloudAppEvents` were **not yet seen** after the first two tests.
- **Where the prompt text is.** It is **not** in the Event Hub stream: not in `AlertEvidence`, not in the `DeviceEvents` detection, and not in the process command line (`claude.exe` only). It **is** in the `description` of the alert returned by the Microsoft Graph security API (`GET /security/alerts_v2/{id}`, application role `SecurityAlert.Read.All`), inside the hook payload of the "Suspicious AI prompt injection blocked" alert (`hook_event_name: userpromptsubmit`, `prompt: ...`). The same payload also carries the session ID and the working folder path. The two antivirus-style alerts did not carry it. So a consumer that wants the prompt must call Graph for the alert. Treat it as sensitive content.
- **Product questions:** is the prompt text in the alert description a supported, documented field, or an implementation detail that may change; and can the prompt be excluded or redacted at the source.

### Plane 4: Purview

- The Management Activity API is **tenant-wide**. In a populated dev/test tenant, hundreds of records arrive from other users and demo agents. Filter to the agents you care about.
- Subscriptions belong to the calling application. A new identity must start its own, and the first content normally takes up to 12 hours.
- **Candidate correlation key:** `AgentId` in `Agent365` records equals the Entra agent identity object ID, and `AgentBlueprintId` equals the blueprint ID (checked against one existing agent). `TraceId`, `OpId` and `ParentId` give the span tree. Still to test with an agent you run: whether the same `AgentId` appears in Entra sign-ins and in Defender `CloudAppEvents`.

### Plane 5: Registry

- With application roles, these worked: agent identities (`servicePrincipals/microsoft.graph.agentIdentity`) and the Copilot package catalog (`copilot/admin/catalog/packages`, hundreds of packages across first-party, third-party and line-of-business). The risky-agents API returned an empty list.
- `agentRegistry/agentInstances`, `agentCollections` and the root returned **HTTP 502 with an empty error body**, with a CLI token and with an app-only token carrying `AgentInstance.Read.All`, including after our own agent was registered. v1.0 returned 400.
- The Azure CLI token cannot reach the registry APIs at all (it lacks the scopes), so you need your own app registration or managed identity.
- **Likely cause (16 Nov):** the Graph `agentRegistry` page says these APIs are replaced by "Agent Registry APIs powered by Microsoft Agent 365", and the Agent 365 Graph API page points to the Copilot package APIs. The old endpoint now fails on the service side, so it is retired or being retired rather than blocked by a role.
- **Workaround that works:** `GET /beta/copilot/admin/catalog/packages` with an app-only token (`CopilotPackages.Read.All`) returned 667 packages. The agents are the ones with type `shared` or `lob` or a populated `agentIdentityId`; each carries platform (Copilot Studio, Foundry, Agent Builder, SharePoint), owners and the agent identity link, and our own registered agent is in the list. The viewer now shows these as plane 5 rows (source `agentPackage`).

## Stage B: the Entra plane end to end (17 Nov)

Built and run in the test tenant. Guide: [`STAGE-B.md`](STAGE-B.md). **Gate passed:** an agent identity signed in as itself and the record reached the canonical store and the UI with its agent ID and blueprint ID.

**How the sign-in was produced.** The registered agent identity authenticates in two steps: its blueprint gets an exchange token with the blueprint client secret (scope `api://AzureADTokenExchange/.default`, `fmi_path` = the agent identity ID), then the agent identity presents that token as a client assertion and asks for a Microsoft Graph token. The CLI keeps the blueprint secret protected for the Windows user that ran it, so only that user on that machine can repeat it ([`scripts/60-agent-signin.ps1`](scripts/60-agent-signin.ps1)).

**What the two records look like (both arrive in `ServicePrincipalSignInLogs`):**

| | Agent identity | Blueprint |
|---|---|---|
| `agent.agentType` | `agenticAppInstance` | `agentIdentityBlueprintPrincipal` |
| `agent.parentAppId` | the blueprint ID | absent (its own `appId` is the blueprint ID) |
| `servicePrincipalId` | the agent identity's object ID (same value as `appId`) | the blueprint principal's object ID (different from `appId`) |
| `clientCredentialType` | `federatedIdentityCredential` | `clientSecret` |
| Resource | Microsoft Graph | AAD Token Exchange Endpoint |
| `agent.agentSubjectType` | `notAgentic` for both | |

So **one agent sign-in produces two records**, and the blueprint's record is the one that shows the secret in use. A consumer that counts agent sign-ins by `agentType` will double count unless it separates the two types.

**Delay, measured on four live records (two sign-in runs):**

| Step | Measured |
|---|---|
| Activity to the Event Hub (Entra's own export) | 197 to 303 seconds (3.3 to 5 minutes). Over a day: median about 3.5 minutes, 95th percentile about 80 minutes (some categories batch) |
| Event Hub to stored in the control plane | 0 to 10 seconds (median about 10 seconds over 11 live records) |
| Activity to stored, end to end | 208 to 307 seconds |

Things that surprised us:
- **The log timestamp and the token do not agree.** The sign-in record's `createdDateTime` is when the token was requested; the token's `iat` claim is five minutes earlier (clock-skew allowance). Use the log time as the event time.
- **Check the page, not only the API.** The first status label ("waiting" between batches) and a cached old page were visible only in the browser. An empty poll must not overwrite the adapter's status.
- **A restart replays a backlog.** The adapter resumes from its stored position, but the first run read 24 hours of records, so "stored minus activity" was 20 hours for those. The control plane therefore reports Entra's delay to the hub and its own live delay separately.
- **Only the stored raw record lets you fix a mapping.** The first mapping left the blueprint ID empty on blueprint records. We corrected the mapping and rebuilt the canonical table from the raw table (`POST /api/remap`), with no new data needed. That is the purpose of keeping both stores.
- **The Entra export is not agent-only.** Of 3,900 stored records, 13 were agent records. The rest are ordinary sign-ins, Global Secure Access traffic (69% of a day's records) and audit events. About 6 KB is stored per record, so the cost is almost all fixed (about 30 to 33 USD a month added by Stage B). See `STAGE-B.md` for the numbers, and `CoreSkipSources` to leave the traffic logs out.

Build notes worth knowing:
- **The App Service plan was Free (F1), not Basic.** An always-on adapter cannot run there (no Always On, daily CPU cap). We moved the plan to B1.
- **Database SKU availability is a subscription restriction that the catalog hides.** B1ms was listed in four Regions and refused in three.
- **Windows PowerShell 5.1 `Compress-Archive` writes backslash paths** that Linux does not unpack into folders (`No module named ui`). Zip with Python.
- **`az webapp deploy` can hang after the deployment has succeeded.** Use `--async true --track-status false` and check the app instead.

## Stage C: all five planes for one agent (17 Nov)

Built and run in the test tenant. Guide: [`STAGE-C.md`](STAGE-C.md). **Gate passed:** one scripted transaction by one registered agent identity left records in all five planes, and the control plane's coverage view shows them for the same agent ID.

| Plane | Records for the agent | Delay measured |
|---|---|---|
| 1 Entra | 5 sign-ins | about 264 s to the hub |
| 2 Execution | 12 spans | about 6 s to the hub |
| 3 Defender | 8 `AgentsInfo` snapshots | snapshot written about 75 s after a state change |
| 4 Purview | 6 `Agent365` audit records | median about 83 s (tenant-wide median about 2.8 hours) |
| 5 Registry | 2 (identity, package) | snapshot |

What we learned:
- **Agent spans reach your own Application Insights, not only Microsoft's backend.** The Agent 365 SDK (`microsoft-opentelemetry`, which replaces the older `microsoft-agents-a365-observability-*` packages the Learn samples still show) exports to the Microsoft-hosted backend and, when you also add Azure Monitor, to your own Application Insights. From there a Log Analytics data export rule carries the spans to an Event Hub in seconds. The Log Analytics workspace must be in the same Region as the Event Hubs namespace.
- **Span attributes that identify the agent:** `gen_ai.agent.id`, `microsoft.a365.agent.blueprint.id`, `microsoft.tenant.id`, `microsoft.session.id`. The `execute_tool` child span carries no agent ID, so it joins to the agent only through the trace ID.
- **Spans contain what people typed.** `gen_ai.input.messages` and `gen_ai.tool.call.arguments` hold the prompt and the tool arguments. We found 13 stored records with prompt text, removed them (purge and re-read) and now strip those attributes before the raw record is written. Decide with the data owner before turning storage of content on.
- **Defender streaming and hunting disagree.** The portal streaming category is `AIAgentsInfo`; hunting calls the table `AgentsInfo`. After enabling the category (a `POST` to the data export settings API, 200 but about 20 s to apply; `PATCH` and `PUT` return 405), nothing about agents arrived on the hub. Hunting returned the snapshot about 75 s after the agent changed state. We poll hunting for plane 3's inventory and keep the stream for alerts and detections.
- **A benign transaction leaves no Defender alert.** Plane 3's record is an inventory snapshot. Do not present it as a detection.
- **`AgentsInfo` links three planes.** It carries `EntraAgentID`, `EntraBlueprintID` and `ObservabilityID`, so it joins Defender to Entra and to the observability data.
- **Purview is fast for agent activity.** The `Agent365` workload records for this agent reached the feed in about 83 seconds (6 records), against a tenant-wide median of about 2.8 hours. Treat the 83 seconds as a small sample.
- **A name pattern over raw device events mislabels ordinary activity.** The viewer's fallback pattern (`agentRegex`) included the name of a pre-existing demo company, so domain controller events (LDAP searches by `dns.exe`) were tagged as agent activity. The viewer no longer applies the pattern to `DeviceEvents`; only antivirus detections named `AIMCP` are tagged there. Keep patterns to identifiers (agent IDs, blueprint IDs, workload names), never to a company or host name.
- **Fixed role grants hide behind the token cache.** A newly granted Graph role did not show for about a day on a managed identity token; requesting the resource with a trailing slash (`https://graph.microsoft.com//.default`) forced a fresh token.
- **Deployment time:** the unattended deploy script ran in about 10 minutes. A new Log Analytics workspace, Application Insights and export rule add a few dollars a month.

Not built yet: replay mode from the design, a clean-from-scratch deployment test, and the teardown for Stages B and C. Access logging was added afterwards (below).

## Access logging (17 Nov)

Built and tested. Guide: [`ACCESS-LOGGING.md`](ACCESS-LOGGING.md). Tested by opening a raw record, a list and the access log as a signed-in user (each appeared with the user, address, target and status), and by trying `UPDATE`, `DELETE` and `TRUNCATE` on the log as the database administrator (all refused, and the attempts showed up in the audit trail a few minutes later).

- **Row-level `pgaudit` for everyone is too noisy; per-role settings fix it.** The adapters read and write constantly. `pgaudit.log` set per role logs every statement for the administrator account only and DDL and role changes for everyone else.
- **Auditing needs a restart.** `pgaudit` must be in `shared_preload_libraries`, so the first run restarts the server. The parameter list shows `isConfigPendingRestart`, which the deploy script now checks so an interrupted run still restarts. In the Azure CLI, `flexible-server restart` takes `-n` for the server name while `parameter set` takes `-s`.
- **The sign-in header is the identity.** App Service authentication adds the user's name and object ID to each request, and removes any copy a caller sends.
- **A page that refreshes itself floods any access log.** The UI polls every 20 seconds, which would have written three rows each time. Automatic requests are marked with a header and logged at most once per person per endpoint per five minutes. A caller can omit the header, which only makes more rows.
- **Logs go to a workspace you can also write to.** The access log is only as strong as the separation between the people being logged and the people who administer the database and workspace; see Limits in the guide.

## Stage D: transactions, estate and reconciliation (18 Nov)

Built and run in the test tenant. Guide: [`STAGE-D.md`](STAGE-D.md). **Gate passed on the second run:** 20 scripted transactions as one registered agent identity all joined in all five planes, and the reconciliation reported all 14 planted mistakes and nothing else. The first run did not pass, and why is the most useful result.

| Plane | Joined (run 2) | Exact | Joined on |
|---|---|---|---|
| 1 Entra | 20 of 20 | 20 | sign-in `correlationId` equals the `client-request-id` the agent sent |
| 2 Execution | 20 of 20 | 20 | session and trace ID |
| 3 Defender | 20 of 20 | 0 | agent identity (inventory snapshot) |
| 4 Purview | 20 of 20 | 20 | session and trace ID, every expected record present |
| 5 Registry | 20 of 20 | 0 | agent identity (snapshot) |

What we learned:
- **The SDK's default trace sampler silently dropped transactions.** First run (`rcp-run-001`): 3 of 20 transactions had no span and no Purview record, and other transactions lost a turn (17 of 20 joined in planes 2 and 4). The missing spans were absent from Application Insights itself, so the loss was in the agent process. The SDK reads `OTEL_TRACES_SAMPLER`, and when it is unset it uses a rate-limited sampler of 5 traces a second (from the SDK source). Short-lived processes lost between 1 in 8 and 6 in 10 single-turn transactions with the default, and none (10 of 10, then 20 of 20) with `parentbased_always_on`. A longer wait before exit did not help (4 of 10). **Nothing reports the drop**, and it removes the same transaction from the Application Insights export and the Agent 365 backend (so from Purview). Evidence completeness needs a decided sampling policy.
- **An exact key from the agent to the Entra sign-in exists, if the agent sets it.** Sending a correlation ID as `client-request-id` on the token request makes Entra record the same value as the sign-in's `correlationId` (20 of 20). The agent also stamps it on its spans (`rcp.token.correlation_id`, as baggage), so plane 1 and plane 2 join exactly without a time window. Without it, the sign-in is matched by agent and time; the sign-in was logged 50 to 105 ms before the first span in this run.
- **Purview `InvokeAgent` records carry an all-zero `AgentId`; `ExecuteToolBySDK` records carry the real one.** Join Purview on `SessionIdentity` and `TraceId`, not on the agent ID. The estate ignores the all-zero value.
- **A failed tool shows in two planes the same way.** The two scripted failures produced a failed span (plane 2) and a Purview result `error` (plane 4).
- **Delays, event to stored (median, worst case):** execution 14 s and 23 s, Purview 164 s and 321 s, Entra 220 s and 416 s. Purview was fast here against the tenant-wide median of about 2.8 hours measured earlier, so treat it as a sample.
- **Planes 3 and 5 describe the agent, not the transaction.** They join on the agent identity only and carry no activity time. Say so; do not count them as per-transaction evidence.
- **Registry owners and sponsors are readable, but names need one more role.** With only `AgentIdentity.Read.All`, owners and sponsors come back as object IDs. Granting `User.ReadBasic.All` returns names and user principal names. In the test tenant, 27 of 34 agent identities had a sponsor and 6 had an owner (packages carry owners for others), so an owner check mostly compares the package owner.
- **The platform's token cache hid the new role again.** The poller asks for Graph by its application ID (`00000003-0000-0000-c000-000000000000/.default`) so a token cached before the grant is not reused.
- **Reconciliation: 14 planted mistakes, 14 reported, none missed.** The first comparison also reported one extra "active agent with no registry record": a managed identity sign-in that the Entra mapping marked as an agent with type `servicePrincipal`. The estate now requires an agentic type for sign-in activity, and blueprint principals (which sign in to mint agent tokens) are left out. After that the report matched the answer key exactly.
- **A shared test tenant is full of other people's agents.** About 200 generated package records and 40 or so identities were not part of the evaluation. `RCP_ESTATE_EXCLUDE` (a regex on names) scopes the estate the way `RCP_AGENT_REGEX` scopes the feed. A package with no identity can have the same name as an identity; the estate folds those together by name.
- **Registry snapshots do not record a return to an earlier state.** Records are stored when something changes and identical records are ignored, so an agent that was disabled and enabled again with nothing else changed shows its older state. A fix needs a stored "last seen" time or the live read.
- **A new shadow agent appears in about 3.5 minutes.** Created from the blueprint with its own credential (`AgentIdentity.CreateAsManager`), the new agent identity reached the Entra audit plane in 142 to 156 s, the registry in about 205 s, and the reconciliation reported it as a shadow agent (medium) at about 207 s; after it signed in, the finding rose to high about 230 s after the sign-in. Two runs, same result. The registry poller reads every 10 minutes, so the worst case is longer.
- **Defender's inventory did not list the new agent identity** within the 14 minutes the first agent was watched (the second was deleted after 4 minutes). Only the registry and Entra noticed it in that time; whether Defender lists such an agent later was not established. A control plane that relies on plane 3 for discovery would miss an agent created this way.
- **Deleting an agent leaves no registry record.** Registry records are snapshots, so a deleted agent stayed in the estate as enabled. Entra writes `Remove service principal` about 150 s after the deletion, and the audit record's target ID matches the agent. The estate now uses that record to mark the agent deleted, so it is not reported as a shadow agent. This needed the Entra audit mapping to keep target object IDs (a re-read of the Entra plane from the raw store).
- **Creation audit records name the agent but carry no agent type or ID in the mapped fields.** `Add service principal` and `Add user sponsor` carry the display name only, so creation is matched by name, removal by object ID.
- **Something outside this repo shut the control plane down overnight.** At 00:07 local time a principal that is not in the tenant stopped the PostgreSQL server (activity log: `flexibleServers/stop/action`), and 30 minutes later the same principal wrote the App Service plan, which dropped it from Basic to Free. The next deployment then failed with "AlwaysOn cannot be set for this site as the plan does not allow it". After a start of the server and `az appservice plan update --sku B1` everything resumed; the adapters picked up from their stored positions and nothing we checked was lost, but the control plane was down meanwhile. This looks like an automatic cost-saving shutdown of lab resources. The activity log shows the same principal deallocating every virtual machine in the subscription at about 05:48 UTC each night, so this is the subscription's own shutdown, which cannot be configured from here. Workaround built: [`KEEPER.md`](KEEPER.md), a Logic App that starts the database, restores the plan and turns Always On back on within one check interval (tested by stopping the database and dropping the plan to Free; a plan cannot go to Free while Always On is on, so the shutdown switches that off first). `50-deploy-core.ps1` also repairs a Free plan or a stopped database before it deploys.
- **Not done:** a local agent (a coding assistant on a device) in the estate. The estate code handles local agents from Defender alert evidence and is tested on invented data; the test tenant had no such evidence in the window.

## Where the prompt text is (18 Nov)

Checked against the stored records. **The Purview audit records carry no prompt text:** 226 `InvokeAgent`, 157 `ExecuteToolBySDK`, 112 `CopilotInteraction`, 103 `AISpanOutput` and 90 `InferenceCall` records hold the agent, user, session, trace, tool name, channel and timings (a `CopilotInteraction` record has an empty `MessageIds` list for a Copilot Studio agent). Microsoft's documentation says prompts and responses are captured through the unified audit pipeline and shown in DSPM Activity Explorer (AI activities) and, because they are stored in the user's mailbox, retrievable with eDiscovery ("Copilot activity"). **Checked in the Purview portal (DSPM, Activity explorer, AI activities tab, 18 Nov):** the tab lists 707 AI interactions for the last two days, including our test agent's. For our SDK agent (`rcp-test-agent`) the detail pane shows the activity (`Invoke Agent` with the user and the agent participant and its blueprint, `Execute Tool by SDK` with the tool name and description), the workload and the agent ID, and **no prompt or response** ("Related activity not found"). For a Copilot Studio agent's interaction the pane reads "Information not available: we couldn't retrieve this prompt and response". Published guidance says reading the text needs two things that were not in place: a **collection policy with content capture selected** for non-Copilot AI apps (the tenant has policies named *Capture Copilot interactions*, *Capture Enterprise AI app interactions* and *Detect SITs shared with AI via network*), and membership of the **Content Explorer Content Viewer** or **Microsoft Purview Data Security AI Content Viewer** role group (Global Administrator and Compliance Administrator are reported as not enough). Neither was changed or tested here, because both widen who can read what people typed across the tenant. **The agent's own spans carry the text** (`gen_ai.input.messages`, `gen_ai.output.messages`, `gen_ai.tool.call.arguments`) when the SDK sends it. The control plane now shows it, with an **Agent** tag and a **Prompt** tag, when content storage is on ([`STAGE-C.md`](STAGE-C.md), Content). That covers SDK-instrumented agents only, not Copilot Studio or Microsoft 365 agents.

## Microsoft 365 Copilot prompts through the Graph export API (18 Nov)

Built and running in the test tenant ([`STAGE-C.md`](STAGE-C.md), Microsoft 365 Copilot prompts). With `AiEnterpriseInteraction.Read.All` granted to the control plane's managed identity and two users named, the poller read 19 prompts and 436 Copilot responses for one user (BizChat 12 prompts, Teams proactive chat 3, task chat 4) with the text stored, in the Prompt view. The second user, licensed but with no Copilot activity, returned none. **Things learned:** the API refuses a filter with only a lower date bound ("Missing 'createdDateTime' value"); a managed identity token cached before the role was granted lacks it, so the poller requests Graph with a trailing-slash resource string; one prompt produces many `aiResponse` records (progress, reasoning and the final answer), so response counts are far above prompt counts; the API has no change feed and no tenant-wide read; Copilot Studio agent conversations are not returned. The one-row-per-request view, the join to the Purview audit record and the Copilot Studio transcripts were built the next day (next section).

## Copilot requests, the Purview join and Copilot Studio transcripts (19 Nov)

Built, deployed and checked against real records in the test tenant ([`STAGE-C.md`](STAGE-C.md), Copilot requests; Linking to the Purview audit record; Copilot Studio conversations).

- **One row per request.** 25 Microsoft 365 requests in 72 hours collapse from several hundred records to one row each, with the answer picked correctly from a stream of progress notes (a task chat: 18 responses, 5 steps, 149 s).
- **The join to Purview is exact for Microsoft 365 Copilot.** In the audit record, `CopilotEventData.ThreadId` equals the export record's `sessionId` and `Messages[].Id` equals its `id`; all 16 requests inside the audit window matched on the exact message. The audit record is also where the **agent** a person chose in BizChat is named (`AgentName`), which the export API does not give.
- **Cross-check that found a real gap.** Six prompts have no response in the export API. For all six the Purview audit record lists the prompt only (`Messages` has one entry), so Copilot produced no response; the two planes agree. Where an audit record lists responses, the export API had them (a record listing 19 messages matched 18 responses and one prompt).
- **A bug in the earlier export reader.** The API gives a response's attachment a new random ID on every read, so the content-keyed raw store kept a new copy of the same message on each poll: 7 messages were stored 416 times (four of them 99 times) among 499 rows. Fixed by numbering the attachments before the record is keyed; the requests view keeps the newest copy of each message, so the old copies do not show.
- **Copilot Studio audit records.** `CopilotInteraction` for a Copilot Studio agent in Teams carries `AgentName`, `AgentId` (the agent identity), `AppIdentity` (`Copilot.Studio.<environment>-<schema name>`), `PlatformAgentId` (`<environment>_<Dataverse agent ID>`), `ThreadId` (`19:...@thread.v2`) **and** `ConversationId` (`a:...`), and an empty `MessageIds`. The transcript is named after `ConversationId`, so that is the join key.
- **Copilot Studio transcripts.** Read for one Teams agent: 255 messages in 24 hours (102 prompts, 153 responses, 19 people), 102 of 102 requests matched an audit record by conversation and time, and the people's sign-in names came from `from.aadObjectId` through Graph. The documented transcript has `timestamp` in epoch seconds and `from.id` hashed; the stored activities carry `timestampMs` as well and `aadObjectId` on the person's own messages. The metadata's `BotId` and `BotName` (the schema name) are not the Dataverse agent ID and display name. Replies name the person's message in `replyToId`, but the log is not always in time order and some replies (a connection-manager card) name an `f:` ID, so a reply is grouped by `replyToId` and otherwise by time; grouping by position put 48 of 153 replies before their prompt.
- **Least privilege has a cost.** The Bot Transcript Viewer role reads every agent's transcripts and cannot read the agent table, so the control plane cannot look an agent up by name and the agents are named by ID. A Power Platform admin with no Dataverse role cannot change roles in the environment; the call that adds an application user gives it System Administrator.
- **Operations.** The tenant's nightly shutdown changed the App Service plan to Free at about 05:31 UTC while a deployment was building, which killed the build and left a Kudu deployment lock that made the next deploy fail with `DeploymentInProgress` ([`KEEPER.md`](KEEPER.md)).
- **Not built:** a Copilot Studio request cannot be matched to its audit record by message (the record lists no message IDs), so the best match is conversation and time; the agent identity (`AgentId`) is not joined to the transcript records in the coverage view.

## Stage E: containment drills (18 Nov)

Built and run in the test tenant. Guide: [`STAGE-E.md`](STAGE-E.md). Three drills, each ended with a person approving the broker's proposal and the agent identity being disabled, read back, timed, and enabled again.

| Drill | Action to proposal | Approve to verified | Action to identity disabled |
|---|---|---|---|
| S3 tool call outside the approved list | 31 s (after the broker fix) | 8 s | 62 s |
| S4 bulk export blocked by the MCP firewall | 221 s | 3.8 s | 339 s (114 s of it a person approving) |
| S5 prompt injection on the device | 68 s | 7 s | 155 s (80 s of it a person approving) |

- **The control plane takes minutes to notice, the command takes seconds.** From the proposal, the disable is verified in 1 to 8 s and Entra's own audit record follows within 0.4 to 1.3 s. The time to contain is dominated by detection (the source's own delay) and by the person.
- **A disabled agent identity is cut off quickly.** New tokens are refused at once (`AADSTS7000112`). A token issued before the disable was refused by Microsoft Graph with HTTP 401 within 8 to 11 s, although it had almost an hour left. Not tested: other resources (the observability API, an MCP server).
- **Detection delay depends on the source.** Tool-call spans: readable in Log Analytics in 9 to 14 s. Defender alert on an endpoint block: 63 s. GSA block: 220 s, the same on Graph and on the Event Hub, so it is inside GSA's logging.
- **The MCP firewall does not govern SYSTEM.** The bulk export called with `az vm run-command` (SYSTEM) was allowed and left no GSA record. An agent running as a service or scheduled task is outside the policy.
- **GSA traffic logs do reach the Event Hub** (the earlier finding said they did not). They arrive about 225 s after the call, with the tool, action, process, user and device. They carry no agent identity for a local agent.
- **A bug that silenced signals:** a proposal nobody approved stayed `pending` after it expired, and the cooldown check counts pending proposals, so a two-day-old proposal suppressed every new signal for the same command. Fixed (expired proposals are marked `expired`). The first S3 attempt was lost to it.
- **A slow loop delays every signal behind it.** The tool-call check shared a loop with the Defender alert read; giving it its own loop cut detection from 144 s to 31 s.
- **The device and the control plane are shut down nightly** by the subscription's automatic shutdown. The drills had to run while the VM was started by hand.

## Third-party connected platform: Amazon Bedrock AgentCore (16 Nov)

One AgentCore agent (a small demo agent, no model) was connected to Agent 365 through **Connected platforms**. Guide and scripts: [`connected-platform/`](connected-platform/README.md).

| Question | Result |
|---|---|
| Does Agent 365 discover it? | **Yes.** A manual sync found 1 agent in about two minutes. It shows in **All agents** with platform *Amazon Bedrock AgentCore*, status **Unmanaged**, version and description carried over from AWS. Owner, Created by and Entra agent ID are empty. |
| Can the control plane read it? | **Yes.** `GET /beta/copilot/admin/catalog/packages` lists it as type `lob`, `platform = AmazonBedrock`, no `owner`, `agentIdentityId` null, and `createdDateTime` equal to the AWS runtime creation time. The viewer shows it in plane 5. |
| Does it get an Entra agent identity? | **No.** The agent identity count did not change and no service principal was created. For third-party connected agents, the Entra identity kill switch does not apply. |
| Does it reach Entra, Defender or Purview? | **No records** for it in any of them. It is a registry and activity-read relationship only. |
| What does Agent 365 do in AWS? | **Reads only.** CloudTrail showed 13 calls by the connection's user from one Microsoft address: `GetCallerIdentity`, `ListAgents`, `ListAgentRuntimes`, `ListHarnesses`, `GetAgentRuntime`, and CloudWatch Logs `StartQuery` and `GetQueryResults`. |
| Activity tab? | **Plain agent: "No data". Instrumented agent: zeros right after the sync (Sessions 0, Exceptions 0, Run-time 0 hrs) and then, the next morning after a fresh sync, Sessions 2, Exceptions 0, Last activity date 16 Nov, with a Sessions-over-time chart.** Agent 365 reads activity during a sync with three CloudWatch queries: spans in `aws/spans` that mention the runtime ID, GenAI message events (`gen_ai.user.message`, `gen_ai.choice`) in the runtime log group for those trace IDs, and the runtime's `spans` log stream. Our spans first missed the runtime ID because `OTEL_RESOURCE_ATTRIBUTES` replaced the attributes the runtime adds. Details and the fix are in [`connected-platform/README.md`](connected-platform/README.md). We had called the agent across 9 distinct session IDs (3 of them after the GenAI message events were added), and 2 were counted, so the rule for what counts as a session is still unclear. The count appeared only after a sync the next day; we did not test whether a longer delay alone would have shown it. Run-time stays 0 hrs and Active users N/A (no user is attached to a call). |
| Does blocking it in Agent 365 stop it? | **No.** After the broker's `package.block`, the package read back `isBlocked = true`, but the AWS runtime and endpoint stayed `READY` and a call still returned 200. The credential was read-only, so it could not have acted. Containment for a third-party agent needs an action on the platform side. |

How the connection works (admin center, November 2026):
- Nine platforms are listed: Amazon Bedrock with AgentCore, Anthropic Claude, Databricks Genie, Google Vertex AI, Oracle Cloud Infrastructure Generative AI, Salesforce Agentforce, ServiceNow, Snowflake AI and UiPath.
- For AWS you choose a single account or the whole organization, one or more Regions, and a sign-in method: **workload identity federation** (recommended, keyless, set up by a script you run in AWS CloudShell) or a **stored credential** (an access key). In the test tenant keyless showed "Keyless sign-in isn't enabled for this connected platform", so the stored credential was used.
- Sync can be manual or on a schedule. After the first sync, agents update only when someone starts a sync.
- Deleting an agent from the registry can delete it in AWS only if the credential has delete permissions. A read-only credential cannot.

AWS prerequisite worth testing early: an AWS Organizations **service control policy** can deny Bedrock agent and AgentCore calls. Three sandbox accounts returned `AccessDeniedException ... explicit deny in a service control policy` for `bedrock-agentcore:*` and `bedrock:ListAgents` in us-east-1. The policy denied everything not on a short allow list in us-east-1 and us-west-2 and left us-east-2 open. A free-plan AWS account is also restricted. Run a read-only list call in your Region before you plan the build.

**Product questions:**
- What does **Block** do for a connected-platform agent (a flag in the registry only, or a call to the platform when write permissions are granted)?
- Can a connected-platform agent be given an Entra agent identity, an owner or a sponsor, and what would that unlock (Conditional Access, the kill switch)?
- Which span attributes and log group layout does the **Activity** tab expect from AgentCore agents, and when do sessions appear? (It queries by runtime ID and GenAI message events. Our instrumented agent showed 0 sessions right after a sync and 2 the next day after another sync; why 2 of 9 session IDs were counted is unexplained.)

## Calling the AgentCore agent from a managed device through Global Secure Access (19 Nov)

The AgentCore demo agent (section above) was called with the AWS CLI from a managed Windows device (an Entra-joined VM with the Global Secure Access client), to see what the network layer records about a call to a third-party agent and whether it could be stopped there. Steps: [`connected-platform/README.md`](connected-platform/README.md), "Call the agent from a managed device". The log was read through `GET /beta/networkAccess/logs/traffic` (application role `NetworkAccess.Read.All`).

| Question | Result |
|---|---|
| Does the call work through Global Secure Access? | **Yes, after one fix.** The AWS CLI first failed with `SSL validation failed ... certificate verify failed: self-signed certificate in certificate chain`. The tenant's TLS inspection re-signs HTTPS traffic with its own chain (a leaf per site, "Microsoft Global Secure Access Intermediate CA2", root "Microsoft Entra TLS Inspection Root CA"). Windows and the browser trust that root, which is in the machine's Trusted Root store. The AWS CLI checks against its own list of authorities (`botocore\cacert.pem`), which does not contain it. |
| Why were AWS endpoints inspected at all? | The TLS inspection policy's **default action is inspect**. It has an explicit inspect rule for the web categories ArtificialIntelligence and AIAgents, and bypass rules for Education, Finance, Government and HealthAndMedicine and for the system's own destinations, but everything else is inspected. All ten AWS hostnames in the log (sign-in, STS, the CLI download and both AgentCore endpoints) were categorized ComputersAndTechnology and intercepted. So the failure is not specific to AI sites: a tool with its own certificate list fails on any site outside the bypass categories. |
| The fix | A copy of the CLI's list with the inspection root added, and the machine environment variable `AWS_CA_BUNDLE` pointing at it (commands in the connected-platform README). The CLI still verifies every certificate; nothing is switched off. Before: an unsigned STS request failed with the SSL error. After: AWS answered `MissingAuthenticationToken`, which means the handshake passed. Then the browser sign-in (`aws login`), the account check, the runtime lookup and the call worked, in two runs. The other way out is a bypass rule for `*.amazonaws.com` and `*.aws.amazon.com` in the TLS inspection policy. That changes a tenant policy, so it was not done. |
| What does the log show for the failed attempts? | Rows with an **empty action**, response code 0, process `aws.exe` and the description `DownstreamHandshakeFailure: BAD_PACKET_LENGTH,DECRYPTION_FAILED_OR_BAD_RECORD_MAC`, in groups of three, one group per failed attempt (15 rows). The log does not say the certificate was rejected. To find these, look for empty-action rows from the process that failed. |
| What does the log show for the call that worked? | One row per HTTPS request, and the agent call is its own row: `POST https://bedrock-agentcore.<region>.amazonaws.com/runtimes/<runtime ARN>/invocations`, response 200, the process (`aws.exe`) and its process ID, the user and the device, and a user agent that names the command (`md/command#bedrock-agentcore.invoke-agent-runtime`). The URL carries the runtime ARN, so it also names the AWS account and the agent. `sentBytes` was 35 for the first call, which is exactly the length of the JSON body of the script's sample prompt (157 for a longer one), so the row carries the size of the prompt, not its text. The runtime session ID (a request header) is not logged: `headers` holds only referrer, origin and the egress IP. |
| Does GSA know it is an agent? | **No.** `isAgentic` is false; `agentTypeName`, `agentTypeId`, `agentVirtualId` and `agenticSessionId` are empty; `aiAgentDetectionDetails` is null; `trafficType` is `internet`. The category is ComputersAndTechnology, and none of the 2,286 rows in the 12 hours checked was categorized AIAgents or ArtificialIntelligence. Compare the earlier test (Correlation test with real agents), where Claude Code was detected from its process and a script from its MCP traffic. A call to a third-party agent through its platform's own API looks like any other API call. |
| Did any policy act on it? | **No.** Profile, policy, rule and policy type are empty on the call's rows. The tenant has security profiles that link an MCP firewall policy, a prompt policy and a web filter policy; none recorded anything for this call. The log does not say which profile covers the device's user, so find that out (the Conditional Access policy that uses the profile) before testing a rule. |
| Can the network layer stop it? | **Not tested yet.** The call goes to a plain hostname (`bedrock-agentcore.<region>.amazonaws.com`; management calls go to `bedrock-agentcore-control.<region>.amazonaws.com`), so a web filtering rule on the hostname is the candidate. A rule on the AIAgents category would not match, because GSA categorizes these hostnames as ComputersAndTechnology. It would cover only traffic from devices that run the GSA client, not calls from other networks or from AWS itself. Planned test: add a block rule, call again, read the denial in the log, remove the rule. |

One run touches these hostnames, which is what a rule that allows the person to use the AWS account but blocks the agent has to name:
- Sign-in, once per CLI sign-in: `signin.aws.amazon.com`, `<region>.signin.aws.amazon.com`, `us-east-1.signin.aws`, `<region>.monitoring.iam.signin.aws`, `d2c.aws.amazon.com`, `vs.aws.amazon.com`.
- Every run: `sts.<region>.amazonaws.com` (who am I), `bedrock-agentcore-control.<region>.amazonaws.com` (find the agent), `bedrock-agentcore.<region>.amazonaws.com` (call it). The call came 13 seconds after the lookup, which was the time spent typing a prompt.
- Installing the CLI: `awscli.amazonaws.com`.

Caveats on the fix: the bundle is a copy, so rebuild it after a CLI upgrade (the CLI brings its own list, not this copy) and if the inspection root is ever replaced. Other tools that do not use the Windows certificate store may fail the same way; that was not tested.

**Product questions:**
- Why is a call to an AgentCore runtime (`InvokeAgentRuntime`) not marked as agent traffic (`isAgentic`, agent type, detection details), when other agents were detected from their process or MCP traffic? Is there a supported way to have GSA recognize third-party agent platforms?
- `bedrock-agentcore.<region>.amazonaws.com` is categorized ComputersAndTechnology. Will agent platform endpoints join the AIAgents category, so a category rule can find them?
- Does the prompt policy apply to calls to a custom agent runtime, and where would a detection be logged?
- Is there a supported way to give tools that keep their own certificate list the TLS inspection root, other than copying it into each tool's bundle?

## A second tenant: a clean-from-scratch run (23 Nov)

Scripts 10, 30, 50, 55 and 40 were run in that order from a fresh clone of this repository, with a new git-ignored config, in an empty resource group of a second dev/test tenant. That tenant already held other demo content (a hub network, virtual machines, sample Agent 365 resource groups, a shared Log Analytics workspace and an Entra diagnostic setting of its own, which the script left alone). The signed-in account was Global Administrator and subscription Owner. The optional steps (the probe app, the SDK agent, the connected platform, the drills) were not repeated. From the first script to the last it took 42 minutes, including diagnosis.

| Script | What happened |
|---|---|
| `10` landing zone | Resource group, Event Hubs namespace and three hubs in under a minute. The Entra diagnostic setting was created, and delivered nothing for five hours (next section). |
| `30` viewer | Four runs, not one. Run 1: no App Service B1 quota in the first region (`Current Limit (B1 App Service instances): 0`); the script's message named the fix and West US 3 worked, as it did in the first tenant. Runs 2 and 3: a dropped connection to Graph, then to the token endpoint. Run 4 finished; an unsigned request got 401. |
| `50` core | One run, 17 minutes: PostgreSQL 16 (B1ms) created on the first try in West US 2, the pgaudit restart, schema and roles, then the code build. The script's check ran while the build was still going and warned 503; the app answered 401 two minutes later. |
| `55` keeper | Under a minute. Its first run failed because the broker app did not exist yet; the next run, ten minutes later, succeeded. |
| `40` broker | Five minutes. An unsigned request got 401. Always On was off until it was set by hand. |

What the planes held in the first minutes after the core started: the Purview feed returned 13 records (10 `Agent365`, 2 `PowerPlatform`, 1 `SecurityComplianceCenter`); the registry returned 56 (20 agent identities and 36 agent packages that the tenant already had); Entra, execution and Defender had none (Entra because a new diagnostic setting took hours to start, below; Defender because streaming is a manual step; execution because no agent has run).

**What broke, and what changed in the scripts**
- **Dropped connections.** Two of the eight script runs stopped on `RemoteDisconnected` from Graph or from the token endpoint, after part of the work was done, and the scripts were not safe to run again: `30` and `40` would have created a second sign-in app registration, and `30` had no handling for the web app that already existed. They now reuse the web app, the app registration, the sign-in consent and the role assignments that already exist, and `Invoke-Az` repeats a **read**, or any command that failed while getting a token (before a request was sent), up to twice. A write that failed after it was sent is not repeated, because a dropped connection does not say whether it happened.
- **The first tenant's Application Insights file was about to be overwritten.** `50` always wrote `%USERPROFILE%\.rcp\appinsights.txt`. `AppInsightsFile` in `config.ps1` now sets it per tenant.
- **Always On.** Only the core's template set it, so the viewer's and the broker's depended on the keeper. `30` and `40` now set it.
- **The final check in `50`** is now a wait of up to eight minutes for a 401, and says "still building" for 503 instead of telling you to stop the app.

### A new Entra diagnostic setting took hours to start, and its Event Hub also carried history

Nothing reached either destination for hours. The Entra setting to the Event Hub was created at 19:22 UTC and the hub enqueued its first message at 00:42, 5.3 hours later. A second setting, to a Log Analytics workspace, was created at 20:29 and its first rows arrived at about the same minute, 4.2 hours later. So the wait was Entra's, not counted from each setting's creation. The destinations were healthy, and nothing reported the wait: the only sign was zero records.

What each destination then received (times UTC, counted at about 04:45 on 24 November):
- **The workspace** got events from the start on, and nothing from before: the earliest event in each table was between 00:37 and 01:10. The events this run's own scripts caused between 19:22 and 00:40 never arrived there (eight audit events among them). A test audit event (a tag added to and removed from our own sign-in app) reached it 5.6 minutes after it happened; a sign-in, 44 seconds after Entra logged it.
- **The Event Hub** held records of three kinds. Measured on each record's own event time against the hub's enqueue time, for 1,323 stored records: 374 **live** (2 to 30 minutes after the event); 69 about **an hour** late (1.05 to 1.28 hours, events from 23:27 to 00:34, the hour before the first message); and 880 that arrived **12.0 to 12.7 hours** after the event. The 12-hour records are in every table. Their event times start at 12:40 on 23 November, which is 6.7 hours before the setting existed and 12 hours before its first message, and they were still arriving at the same lag: at 04:46 the newest was from 16:44. Nothing from between 16:44 and 23:27 had arrived. Why the hub got history and the workspace did not is unknown. So is whether the events from the wait, including those this run's scripts caused from 19:22, will arrive at the same 12-hour lag (between about 07:00 and 12:40 on the 24th). That has not been checked.
- **Some records repeat.** The same `id` arrives two or three times, a few minutes apart, each copy with a later `time` (one managed-identity sign-in came at 02:49, 02:51 and 02:54). Counted at about 04:30, a managed-identity table of 226 rows had 14 extra rows, a non-interactive one of 370 had 11 and a service principal one of 104 had 15; audit and interactive sign-in records had none. The store keeps a record once only when its JSON is identical, so each copy is a row. A fix, not made here, is to key sign-ins by their `id`.

- **What to do.** Create the Entra diagnostic setting (script 10) a day ahead, as for the Purview feed, and do not start diagnosing a silent hub in the first hours. Expect the hub's first day to include records up to 12 hours old: the control plane reports Entra's delay to the hub separately from its own (see "A restart replays a backlog"), so they show as a 12-hour delay to the hub, not as a slow control plane. Count sign-ins by `id`.
- **Correction: the events from the wait.** An earlier version of this section said that events logged during the wait were not exported afterwards, to either destination, and that the wait was four hours for both. That held for the workspace only. For the hub it was unverified and, as above, the hub delivered events from before its own setting existed. The waits were 4.2 hours (workspace) and 5.3 hours (hub).
- **Correction: key authentication.** An earlier version of this section, of script 10 and of the README said the export delivered nothing because Event Hubs key (SAS) authentication had been forced off, and script 10 skipped the Entra setting for that reason. **That was wrong.** A policy set assigned at the tenant's root management group does have a modify effect that sets `disableLocalAuth` to true on every Event Hubs namespace (the activity log shows it acting one second after the namespace write, and setting it back returned `true`), and the namespace has been in that state since it was created. The Entra export delivered into it anyway (the setting is configured with the namespace's shared access rule; how the export gets through with keys off is not known). I took hours of silence as evidence of a block when it was the activation delay. The policy is still worth knowing about (consumers here use Entra roles, so nothing else broke), and script 10 now only mentions it.
- **Not yet tested with keys off:** the Defender streaming setting to the Event Hub, and the Log Analytics data export rule that carries the agent's spans (plane 2). That the Entra export got through suggests Microsoft's own exports are not stopped by the policy, which is an inference, not a test.

### The Log Analytics route for the Entra plane (an alternative; not needed here)

Built while the key-authentication diagnosis above, which was wrong, seemed to make it necessary. It works and stays in the repo as an option, for example when you would rather query Entra logs with KQL next to your other tables, or cannot use an Event Hub for them. `EntraSource = 'loganalytics'` in `config.ps1`, then `50-deploy-core.ps1` (it was re-run over the existing deployment and finished in 10 minutes, a re-run test in itself). The template gives the app Log Analytics Reader on the workspace only and sets two app settings; the script creates a second Entra diagnostic setting to the workspace; a reader, [`adapters/entra/loganalytics.py`](adapters/entra/loganalytics.py), turns each workspace row into the record the Event Hub route carries, so the mapping did not change. How it works and what to know: [`STAGE-B.md`](STAGE-B.md), "An alternative: the Entra logs through Log Analytics".

What was checked on real rows once the export started, and what was not:
- **The deployed app stored them correctly.** In the first 15 minutes it stored 41 rows (25 non-interactive sign-ins, 15 managed-identity sign-ins, the first of them a demo virtual machine's, and 1 audit event). A row built from a real sign-in has the shape of the Event Hub record (the `Agent` text parsed into an object, the Entra tenant taken from `AADTenantId`, not from the workspace's `TenantId`), and its canonical row is right: person, app, resource, outcome, agent type `notAgentic`. The audit event, an `Update service principal` on our sign-in app by the signed-in admin, came out with the right operation, actor, resource and target ID.
- **Delay.** Entra logs a sign-in a minute or two after it happens, the workspace has it 44 to 338 seconds after that, and the reader polls every two minutes. From the event to the stored row it averaged 277 seconds for non-interactive sign-ins, 334 for managed-identity sign-ins and 395 for the audit event, against 3.5 to 5 minutes measured for the Event Hub route in the first tenant.
- **API facts.** The API returns `dynamic` columns as JSON **text**, not objects, so the reader parses text. A `union` of the tables would have renamed `Agent` (dynamic in one table, string in the others), so each table is queried alone. All seven Entra tables exist in a fresh workspace, including `AADRiskyAgents` and `AADAgentRiskEvents`.
- **Checked offline** with rows written to the real column names ([`adapters/entra/selftest_loganalytics.py`](adapters/entra/selftest_loganalytics.py)), including what no real row covered: an audit row for an agent identity, an agent identity's service principal sign-in (`Agent` as a string), both agent risk tables, and the polling rules (rows once, the overlap, a capped batch, a missing table, a refused table). One mapping fix came out of it: for `AgentRiskEvents`, `Id` is the risk event and `AgentId` is the agent, and the mapping took `Id` as the agent.
- **Not seen on real data:** the agent fields (no agent identity signed in during the test) and the two risk tables (no rows).
- **Against the Event Hub.** For the period both ran, every record the workspace route had stored (193 rows) had a twin, the same table and `id`, in the hub's feed. The hub also held 8 non-interactive sign-ins that the workspace route had not stored when it was stopped, and the history described above, which the workspace never had. The route lost nothing it had.
- **Switched back.** After the corrections above, the core went back to the Event Hub route in this tenant: `EntraSource = 'eventhub'` and `50-deploy-core.ps1` again (10.5 minutes). Both routes feeding one store would count every event twice, so three things followed: the 193 workspace-fed rows were removed with `infra\purge-plane.py --feed loganalytics` (the hub's 1,373 rows and the read position were kept, and no row was left without its raw record); the workspace's diagnostic setting `rcp-eval-entra-loganalytics` was deleted, and so was the app's Log Analytics Reader role on the workspace, because the template stops asking for a role but does not remove it. A test audit event made afterwards (a tag added to and removed from our own sign-in app) reached the store through the hub alone: 164 and 219 seconds after the event for the two changes, of which 149 and 203 seconds to the hub and 15 and 16 seconds from the hub to the store.

## Write side: sending commands back (action broker)

Built and proven in the test tenant on 16 Nov. Details: [`broker/README.md`](broker/README.md).

| Product | Command | Result |
|---|---|---|
| Entra Agent ID | Disable and enable an agent identity (`PATCH .../microsoft.graph.agentIdentity`, `AgentIdentity.ReadWrite.All`) | Worked. The viewer showed `Update service principal` by the broker. |
| Agent 365 | Block and unblock a package (`POST .../packages/{id}/block`, `CopilotPackages.ReadWrite.All`) | Worked, with a side effect (below). |
| Defender | Tag an incident (`PATCH /security/incidents/{id}`, `SecurityIncident.ReadWrite.All`) | Worked on an active incident. An incident with status `redirected` accepted the call but kept its tags. |
| Entra Conditional Access | Create a report-only policy that blocks one agent identity (`includeAgentIdServicePrincipals`), then delete it | Worked. The viewer showed `Add conditional access policy` by the broker. |
| Purview | DLP policy changes | Not built. No Graph management API for DLP policies; Security & Compliance PowerShell only (not tested for unattended use). |

Things worth knowing:

- **Package and identity are one switch.** Blocking a package disabled its agent identity within about 15 seconds, and unblocking enabled it again. Disabling the identity marked the package blocked. Both show as `Update service principal` by "Microsoft 365 App Catalog Services". Plan for one command to affect both.
- **Reads lag writes.** The agent identity and the package showed the old value for several seconds after a successful `204`. The broker polls the object and reports `unverified` if the change is not seen.
- **A role granted a moment ago may not work for up to a day.** The platform caches managed identity tokens per resource string. The broker reads `miResource` from its config, so change it (add or drop the trailing slash) after granting a role.
- **The broker needs `Policy.Read.All` as well as `Policy.ReadWrite.ConditionalAccess`** to list policies.
- **Not found:** an API for Agent 365 per-tool governance, or for Defender AI agent runtime-protection settings. They look portal-only today.

## Risk signal to proposed command

A Defender alert titled "Suspicious AI prompt injection blocked" (replayed) produced a pending `agent.disable` proposal in the broker with the alert's own timestamps attached. Nothing ran until a person approved it. See `broker/README.md` for the limits (agent identity or package only, never a device or user) and how timing is measured.

- The alert has no Entra agent identity to point at when the agent is a local one such as Claude Code, so the rule names the identity to contain. Discovering that link automatically is still open.
- `alerts_v2` returned alerts with `createdDateTime` and `firstActivityDateTime`, which are the two timestamps needed for "activity to alert" and "alert to broker" timing.

## Licensing observation

Same three read-only calls, two kinds of caller (16 Nov, tenant with E7):

| Caller | Copilot package catalog | Agent identities | `agentRegistry/agentInstances` |
|---|---|---|---|
| App-only (no user, so no license) | 200 (672 packages) | 200 | 502 |
| Delegated, licensed user (E7, Global Administrator) | 200 (672 packages) | 200 | 502 |

- The app-only result shows these reads are not gated by a user license, and the delegated licensed result matches it.
- `agentRegistry` fails the same way for both callers, so its 502 is not a license effect.

## Hosting findings

- Managed identity works for all three kinds of access: Event Hubs (Azure role), Microsoft Graph (application roles) and the Office 365 Management API (application roles).
- B1 App Service quota can be zero in a region. Plans can be in a different region from the resource group.
- A freshly created identity can take a minute or two before role assignments succeed.
- Turn Entra sign-in on **before** the first code deploy. App Service Authentication on an app created with the CLI needs the config-version upgrade step first.

## What to ask Microsoft (collected)

| # | Question |
|---|---|
| E1/E3 | Where do `agentSignIn` events land, and what do `RiskyAgents` and `AgentRiskEvents` contain? |
| O1 to O3 | Which destination do SDK agents write telemetry to, and can the customer own it? Do the tables support export? What is the schema? |
| O5 | Can prompt and response content be excluded at the source? |
| D1/D2 | Which Defender tables are streamable? Does AI runtime protection ever produce `BehaviorInfo`? (Not in this tenant: the only `BehaviorInfo` rows were a Defender for Cloud run-command behavior.) |
| P3 | Do Copilot-style and Agent 365-style audit records overlap for the same interaction? |
| R1 | Is `agentRegistry/agentInstances` retired? If so, what is the supported unattended read path for agents without a Copilot package (for example local agents)? |
| C1 | How should Device table volume be sized and filtered at scale? |
| T1 | Why do a Copilot Studio transcript's `metadata` `BotId` and `BotName` differ from the Dataverse agent ID and display name (the schema name)? |
| T2 | Why does a Copilot Studio `CopilotInteraction` audit record list no message IDs, and can it name the activity ID of the person's message so a request can be matched exactly? |
| T3 | Why does the Copilot interaction export API return no response for some prompts whose audit record lists the prompt only: refused, failed or still running, and is the reason logged anywhere? |
| T4 | Can a role narrower than Bot Transcript Viewer read transcripts of named agents only, and can an application user be added with a chosen role through an API without first being System Administrator? |
| N1 | Why is a call to a third-party agent runtime (AgentCore `InvokeAgentRuntime`) not marked as agent traffic in the Global Secure Access log (`isAgentic`, agent type, detection details), when other agents were detected from their process or MCP traffic? |
| N2 | `bedrock-agentcore.<region>.amazonaws.com` is categorized ComputersAndTechnology. Will agent platform endpoints join the AIAgents category, so a category rule can find them? |
| N3 | Does the prompt policy apply to calls to a custom agent runtime, and where is a detection logged? |
| N4 | Is there a supported way to give tools that keep their own certificate list the TLS inspection root, other than copying it into each tool's bundle? |
| N5 | Why does a new Entra diagnostic setting take hours to start delivering (4.2 and 5.3 hours in the second tenant, to a workspace and an Event Hub), does anything report that it is waiting, and why did the Event Hub, but not the workspace, also deliver events from before its setting existed, at a steady lag of about 12 hours? Will the events from the wait arrive that way? |
| N6 | Do the Defender XDR streaming setting and the Log Analytics data export rule to Event Hubs work when the namespace has key authentication disabled? The Entra export did. (Not tested yet.) |

## Fresh end-to-end run and timing (16 Nov)

A new prompt-injection test was run on the managed device while the hosted viewer and the broker were watching. Times are UTC.

| Step | Time | Since the block |
|---|---|---|
| Defender blocks the prompt (`DeviceEvents` `AntivirusDetection`) | 17:06:26 | 0 |
| Alert first activity (`AlertInfo`, `AlertEvidence`) | 17:06:53 | +27 s |
| Alert created in Defender (Graph `createdDateTime`) | 17:07:56 | +90 s |
| `DeviceEvents` detection in the Event Hub | 17:09:20 | +174 s |
| `AlertInfo` in the Event Hub | 17:09:27 | +181 s |
| `AlertEvidence` (with the AI agent entity) in the Event Hub | 17:09:33 | +187 s |
| Alert visible to the broker through Graph `alerts_v2` | by 17:09:39 | about +193 s |
| Proposal created in the broker | 17:13:18 | see below |

- The proposal was late for a reason that is our own: the rule matched `prompt injection`, but this alert was titled **'SuspPrompt' malware was prevented** (threat `Trojan:AIPromptInject/SuspPrompt.SA`). An earlier run used `'PromptInjection'`. The title changes with the signature, so match on the threat family, not one title. After the rule was widened the proposal appeared within one 30-second poll.
- **Why the stream and Graph disagreed (explained, and one real bug found).** The test fired three detections. Defender **reused an open alert** for "Suspicious AI prompt injection blocked": the same alert object, created on 12 Nov and still `new` in incident 71, was updated with `lastActivityDateTime` 17:06:54 and `lastUpdateDateTime` 17:07:56. So no new alert was created, Graph's list filtered on `createdDateTime` never showed it, and `AlertInfo` (written once, when an alert is created) had no new row, while `AlertEvidence` (written for each firing) did. That is Defender's alert grouping working as designed. The bug was ours: the broker's watcher filtered on `createdDateTime`, so a repeat attack on a device with an open alert would never have raised a proposal. It now polls on `lastUpdateDateTime`, treats a new `lastActivityDateTime` as a new signal, and times the signal from the activity, not from the old creation time.
- **Design consequence for a consumer:** do not use `AlertInfo` rows to count attacks. Use `AlertEvidence` (or `lastActivityDateTime` on the Graph alert) for repeat activity, and read `AlertInfo` for the alert's first appearance only.
- The second alert, "An active 'SuspPrompt' malware was detected", was created in Graph at 17:19:38, about 13 minutes after its `AlertInfo` row (17:06:54), so alert creation time in Graph can lag the stream.
- A real alert produced a **pending** proposal and nothing ran.

## Correlation test with real agents (Stage A, end-to-end run)

Two local agents were run on a managed Windows device: a script agent (`node.exe`) and Claude Code (`claude.exe`). Both called a hosted MCP server through Global Secure Access (GSA) with an MCP firewall policy that blocks one tool (a bulk PII export) and allows three others. Each ran several times.

| Plane | What arrived for these runs |
|---|---|
| 3 Defender | Process events for both agents. Two prompt-injection alerts for Claude Code, with an `AlertEvidence` set that includes an `AIAgent` entity (name, vendor, `LocalAgent`, hosting platform `Local`). |
| 1 Entra | User sign-ins for the GSA client, all `notAgentic`. **No record carries an Entra agent identity**, because neither agent signs in as one (they run under the signed-in user's credentials). |
| 4 Purview | Only user sign-in events. Nothing names either agent. |
| GSA traffic logs | **Not in the Event Hub** (see below), but available through Microsoft Graph and rich: see below. |

**GSA traffic logs through Graph (`GET /beta/networkAccess/logs/traffic`, application role `NetworkAccess.Read.All`).** Each transaction is one MCP call. Useful fields: `action` (allow or block), `policyName` and `policyRuleName`, `mcpPrimitiveName` (the tool called), `mcpProtocolVersion`, `isAgentic`, `agentTypeName` (`Claude Code` for the endpoint-detected agent, `AgenticTraffic` for the script), `aiAgentDetectionDetails` (confidence and evidence, for example `ENDPOINT_PROCESS` at 90 and `MCP activity, Mcp call` at 100), `initiatingProcessName`, `httpUserAgent`, `userId`, `userPrincipalName`, `deviceId`, `connectionId`, `transactionId`, `agenticSessionId`. The block shows as `action = block` on the tool `export_customer_pii` with policy rule `Block-PII-Export`; the allowed tools show as `allow`. `agentVirtualId` and `aiAgentDetails.id` were empty for both local agents.

**What joins what (confirmed):**

| Key | GSA traffic | Defender | Entra |
|---|---|---|---|
| User object ID (`userId`, `AccountObjectId`) | yes | yes (`AlertEvidence` user entity) | yes (sign-ins) |
| Device: the Entra device ID | `deviceId` | `DeviceInfo.AadDeviceId` | sign-in `deviceDetail` |
| Time | `createdDateTime` | `Timestamp` | `time` |
| Agent identifier | `agentTypeId` (a GUID for the agent type) | `AIAgent` entity `AgentId` (a hash) | none |

So for **local agents** the joinable keys are **user object ID, device ID and time**. The agent identifiers do not match across planes. `AgentId` equal to the Entra agent identity object ID is still proven only for agents that actually authenticate as an agent identity (Microsoft sample agents so far). Joining an agent that runs on a user's credentials to its Agent 365 identity needs an agent that signs in as its agent identity (Stage C).

**Event Hub finding.** The Entra diagnostic setting accepted the `NetworkAccessTrafficLogs` category, but no GSA record reached the hub in more than 30 minutes, although the transactions were visible in the GSA portal and through Graph. Treat the Graph API as the supported way to read these logs until the diagnostic path is confirmed.
- **Product question:** does the `NetworkAccessTrafficLogs` diagnostic category export to Event Hubs, and with what delay?
- **Product question:** why are `agentVirtualId` and `aiAgentDetails.id` empty for local agents?
