# Reference Control Plane

A small, neutral **landing zone and live viewer for the five Agent 365 data planes**. It receives Entra, Agent 365 observability, Defender XDR, Purview and registry data the same way your own platforms would, and shows each plane's state, volume, delay and records on one page, hosted in your own tenant behind Entra sign-in.

It is a **stand-in** for the platforms you will eventually feed (a registry and approval platform, an enforcement platform, a user-facing platform). It proves the Microsoft side of the contract: export path, schema, keys and latency. You keep the adapters and schema as your integration reference.

> **Status.** Stages A to E (the five planes, hosting, the stored control plane, transactions and reconciliation, and the containment loop with its broker and three drills) are built and were verified against a test tenant in November 2026. Stage F in [Part 8](#part-8-design-and-the-stages-still-to-build) is not built. Plane 2 (observability) and the registry call have open product questions, listed in [`FINDINGS.md`](FINDINGS.md).
>
> **What was re-run and what was not.** The viewer code and the sign-in, managed identity and role steps in `30-deploy-viewer.ps1` come from commands that were run and verified in a live tenant. The numbered scripts were then assembled from those commands and parse-checked. On 23 November 2026 scripts 10, 30, 50, 55 and 40 were run end to end from a fresh clone, in an empty resource group of a second tenant. They worked after the fixes recorded in [`FINDINGS.md`](FINDINGS.md) ("A second tenant"): all three apps answered 401 to an unsigned request and all five adapters ran without errors; the Entra plane delivered its first records only after five hours, for the reason given there. The optional steps (the probe app, the SDK agent, the connected platform, the drills) were not repeated. Expect to fix a small thing or two on a first run, and tell me what you hit.

---

## What you will have at the end

- An Event Hubs namespace with three hubs (`entra-agent-identity`, `agent365-otel-execution`, `defender-agent-security`) receiving Entra and Defender data.
- A hosted web page (`https://<your-app>.azurewebsites.net`) showing all five planes live, with a "not delivering yet: Stage X" note on any plane that has no data, so it can be shown before every stage is finished.
- No secrets anywhere: the page reads with a managed identity, and people sign in with Entra.

| Plane | How it gets to the page |
|---|---|
| 1 Entra Agent ID | Entra diagnostic setting, then Event Hubs. Global Secure Access (MCP firewall) traffic is added from Microsoft Graph |
| 2 Agent 365 observability | Event Hubs (destination still to be confirmed) and Agent 365 spans found in the Purview audit feed |
| 3 Defender XDR | Defender Streaming API, then Event Hubs |
| 4 Purview | Office 365 Management Activity API (polled) |
| 5 Agent 365 registry | Microsoft Graph (polled) |

Each plane keeps its own records. Nothing is merged or de-duplicated early.

---

## Prerequisites

| Need | Why |
|---|---|
| A **dev/test tenant** with Agent 365 enabled and an Azure subscription in it | Never use production. The scripts create resources and grant read-only roles. |
| Azure CLI 2.60 or later, PowerShell 7, Python 3.10 or later (only for the local viewer) | The scripts use `az` and PowerShell. |
| An account that can create resources in the subscription **and** is Global Administrator or Privileged Role Administrator and Security Administrator | Creating the Entra diagnostic setting, app registrations and application role grants needs directory roles. |
| A user with Defender portal access to change Streaming API settings | Part 2 is manual. |
| Quota for an App Service plan (B1) in your chosen region | Some subscriptions have zero B1 quota in some regions. See Troubleshooting. |

Sign in once: `az login --tenant <TENANT_ID>`.

---

## Part 1. Landing zone for planes 1 and 3

1. Copy `scripts\config.example.ps1` to `scripts\config.ps1` and replace every `<PLACEHOLDER>`. The file is git-ignored.
2. Run:

   ```powershell
   cd reference-control-plane\scripts
   .\10-create-landing-zone.ps1
   ```

   It creates a tagged resource group, a Standard Event Hubs namespace (1 throughput unit) with three hubs, and a **second** Entra diagnostic setting (`rcp-eval-entra-agent-identity`) that sends `AuditLogs`, `SignInLogs`, `NonInteractiveUserSignInLogs`, `ServicePrincipalSignInLogs`, `ManagedIdentitySignInLogs`, `RiskyAgents` and `AgentRiskEvents` to the `entra-agent-identity` hub. It never edits an existing diagnostic setting.

3. **Verify:** in the portal open the namespace, then `entra-agent-identity`, then **Data Explorer**. Any change to an app or agent in the tenant produces records within a few minutes.

> Entra diagnostic settings require a namespace-level shared access rule (`RootManageSharedAccessKey`). Nothing in this build reads with it: consumers use Entra ID roles.
>
> **A new Entra diagnostic setting can take hours to start, and its Event Hub can also carry history.** In the second test tenant nothing arrived for 4.2 hours (to a Log Analytics workspace) and 5.3 hours (to the Event Hub). The workspace then received only new events, while the hub also received events up to 12 hours older than that, from before its own setting existed, at a steady 12-hour lag. Nothing reports the wait: the setting exists and the hub is healthy. Create it a day ahead and do not diagnose an empty hub in the first hours ([`FINDINGS.md`](FINDINGS.md), "A second tenant"). If your organisation switches key (SAS) authentication off on Event Hubs, as a policy did there, the export still delivered. If you would rather not use an Event Hub for the Entra logs, [`STAGE-B.md`](STAGE-B.md) ("An alternative: the Entra logs through Log Analytics") describes one: set `EntraSource = 'loganalytics'` in `config.ps1` before you run `50-deploy-core.ps1`.

---

## Part 2. Defender streaming (manual)

A person with the right role does this in the Defender portal.

1. **System > Settings > Microsoft Defender XDR > Streaming API > Add**.
2. Target **Event Hub**, your namespace, hub `defender-agent-security`.
3. Tick `AlertInfo`, `AlertEvidence`, `BehaviorInfo`, `BehaviorEntities`, `CloudAppEvents` and any agent table in the list.
4. **Leave the high-volume Device tables off** (`DeviceRegistryEvents`, `DeviceFileEvents`, `DeviceImageLoadEvents`, `DeviceNetworkEvents`, `DeviceProcessEvents`, `DeviceLogonEvents`, `DeviceFileCertificateInfo`, `DeviceNetworkInfo`). One idle test VM produced about 75 events a minute, 45% of them registry events. Turn them on only to size the cost.
5. To see a real security event, trigger a test detection on a device with Defender for Endpoint AI agent runtime protection (for example the prompt-injection test in the [Claude Code + Defender demo](../../claude-code-defender-demo/README.md) in this repo).

**Verify:** a blocked prompt-injection test arrives in the hub as a `DeviceEvents` record with `ActionType = AntivirusDetection` about a minute after it happens.

---

## Part 3. Create an agent so there is something to see

Any change to an agent identity produces Entra records. The quickest way is the Agent 365 CLI (`a365`): sign in as an administrator, run its setup for a throwaway agent name, and watch the audit events (blueprint created, sponsor added, service principal added, consent) arrive in the `entra-agent-identity` hub. You can also create an agent blueprint and identity in the Entra admin center.

Name the test agent with a prefix you can filter on, and put that prefix in `AgentPatterns` in `config.ps1`.

### Part 3b. Optional: add a third-party connected platform agent

To see what Agent 365 shows for an agent that does not run on a Microsoft platform, connect an Amazon Bedrock AgentCore agent through **Connected platforms**. Build and connect it with the scripts in [`connected-platform/`](connected-platform/README.md). Check first that your AWS Organization does not deny Bedrock AgentCore in your Region.

---

## Part 4. Optional: run the viewer on your own machine

The hosted viewer (Part 5) is the main path. To run it locally first:

1. `scripts\20-create-probe-app.ps1` creates a read-only app registration and writes its secret to a file **outside this repo** (`ProbeSecretFile` in `config.ps1`). It also starts the Purview audit feed subscriptions.
2. Copy `viewer\config.example.json` to a location outside any shared folder, fill it in, and set `RCP_CONFIG` to its path.
3. `pip install -r viewer\requirements.txt`, then `viewer\run-viewer.cmd` and open http://127.0.0.1:8750. The server binds to localhost only.

See [`viewer/README.md`](viewer/README.md) for the config keys.

---

## Part 5. Host the viewer in your tenant

```powershell
.\30-deploy-viewer.ps1
```

It does, in this order:

1. Creates an App Service plan (Linux) and a Python 3.12 web app with a **system-assigned managed identity**.
2. Gives the identity **Azure Event Hubs Data Receiver** on the three hubs only.
3. Gives the identity read-only application roles: Graph `AgentIdentity.Read.All`, `AgentInstance.Read.All`, `AgentIdentityBlueprint.Read.All`, `AgentCollection.Read.All`, `AgentRegistration.Read.All`, `IdentityRiskyAgent.Read.All`, `CopilotPackages.Read.All`, `AuditLogsQuery.Read.All`, `SecurityAlert.Read.All` (for the alert details view), `NetworkAccess.Read.All` (for Global Secure Access traffic), and Office 365 Management APIs `ActivityFeed.Read` and `ActivityFeed.ReadDlp`. The disable action (`AgentIdentity.EnableDisable.All`) is deliberately not granted.
4. Creates a sign-in app registration with **assignment required** and assigns only the users in `ViewerUsers`.
5. Switches Entra sign-in on **before** the code is deployed, then deploys the zip, then checks that an unsigned request gets a 401 or a redirect.

Open the URL in a browser signed in as an assigned user. First start takes a few minutes.

**What you should see**

- Entra: delivering, with your test agent's creation events.
- Defender: delivering once Part 2 is done.
- Registry: your agent identities and the agent packages from the Copilot package catalog (the Agent 365 registry read path), plus the live status of the retired-looking `agentRegistry` API.
- Purview and observability: possibly "waiting for data", with the stage that fills them. The page switches to live on its own when data arrives.

**Scope.** The Purview audit feed is tenant-wide, so the viewer keeps only records that match `AgentPatterns`. Widen the patterns if you want more of the tenant's agent activity (for example the sample Copilot Studio agents that dev/test tenants often contain). Records from tenant users that are not agent-related stay filtered out. Tenant, subscription and resource names are masked in every response using `MaskPatterns`.

> If the tenant also holds resources that are not yours (shared workspaces, shared Event Hubs), do not read or edit them. This build only ever creates its own resource group and its own diagnostic setting.

### Part 5a. Stage B: store the Entra plane (database, adapter, UI)

The viewer only watches. Stage B stores: a PostgreSQL database with a raw and a canonical table, an adapter that fills them from the Entra hub, and an API and UI on top. It needs a Basic or higher App Service plan and costs about 15 to 20 USD a month for the database. Read [`STAGE-B.md`](STAGE-B.md), then run `scripts\50-deploy-core.ps1`.

### Part 5c. Stage C: all five planes and the scripted transaction

Adds the execution, Defender, Purview and registry adapters, a Log Analytics workspace and Application Insights (with an export rule to an Event Hub), and a test agent built on the Agent 365 SDK. It ends with the coverage view, which shows one agent's records in every plane. Read [`STAGE-C.md`](STAGE-C.md), then run `scripts\50-deploy-core.ps1` again. It changes one Defender setting (the streaming category `AIAgentsInfo`); save the current settings first so you can revert.

### Part 5d. Access logging

The control plane records who read what: an append-only access log in the database (shown in the UI under **Access log**), a database audit trail, and web hosting logs, all in the Log Analytics workspace. `50-deploy-core.ps1` sets it up and restarts the database once. Read [`ACCESS-LOGGING.md`](ACCESS-LOGGING.md).

### Part 5e. Stage D: transactions, estate and reconciliation

Adds the correlation service (one transaction followed across the planes, with the strength of each match), the estate and the approved-agent reconciliation, 20 scripted transactions, and the owner and sponsor read in the registry poller. Two new buttons in the UI: **Transactions** and **Reconciliation**. Read [`STAGE-D.md`](STAGE-D.md) and [`estate/README.md`](estate/README.md), then run `scripts\50-deploy-core.ps1` again (it adds tables and the `User.ReadBasic.All` read role).

---

### Part 5g. Stage E: containment drills

Three timed drills (a tool call outside the approved list, a bulk export blocked by the MCP firewall, and a prompt injection on a device), each ending with a person approving and the agent identity being disabled, then enabled again. Read [`STAGE-E.md`](STAGE-E.md). It adds two signal rules to the broker and the roles they need (`scripts\40-deploy-broker.ps1` with `BrokerToolRules` and `BrokerGsaRules`). S4 and S5 need a signed-in session on a managed device.

---

### Part 5f. Keeper: stay up when an automatic shutdown switches resources off

If your subscription stops databases and shrinks App Service plans on a schedule (a lab or demo subscription often does), deploy the keeper: a small Logic App that starts the database, restores the plan and turns Always On back on, using its own managed identity limited to the resource group. Read [`KEEPER.md`](KEEPER.md), then run `scripts\55-deploy-keeper.ps1`.

---

### Part 5b. Optional: add the action broker (the write side)

The viewer is read-only on purpose. To send commands back (disable an agent identity, block an Agent 365 package, tag a Defender incident, create a report-only Conditional Access policy), deploy the separate broker. It has its own identity, an approval step, an audit log and a read-back check. Run `scripts\40-deploy-broker.ps1` (add `-EnableTier2` for Conditional Access) and read [`broker/README.md`](broker/README.md) first.

---

## Part 6. What to say about each plane

Say these plainly when you show it.

| Plane | State to report |
|---|---|
| 1 Entra | Proven. Audit events carry `agentType`; sign-ins ride in the normal sign-in categories. |
| 2 Observability | Destination unconfirmed. Spans were visible through the Purview audit feed. |
| 3 Defender | Proven for device events, the block and `AlertEvidence` (including the AI agent entity). The prompt text is not in the stream; the viewer fetches it from the Graph alert on request. |
| 4 Purview | Subscribed. Content can take up to 12 hours the first time. |
| 5 Registry | Agent identities and the Copilot package catalog work. `agentRegistry` returned HTTP 502 in the test tenant (the API is being replaced by Agent 365). |

Do not call it production-ready. Several of these features are in Preview. Details and evidence: [`FINDINGS.md`](FINDINGS.md).

---

## Part 7. Tear down and cost

```powershell
.\90-teardown.ps1
```

It asks you to type the resource group name, then removes the Entra diagnostic setting, the app registrations and the resource group. **Delete the Defender streaming setting yourself in the Defender portal.**

| Item | Approximate cost |
|---|---|
| Event Hubs Standard, 1 TU | about $1 a day plus ingress |
| App Service B1 | about $13 a month |
| Defender Device tables (if you turn them on) | the cost driver at scale. Size it before you quote it. |

Delete the resource group when you pause for more than a few days.

---

## Part 8. Design and the stages still to build

### Architecture

```mermaid
flowchart LR
    subgraph SRC["Microsoft sources"]
      E["Entra diagnostic settings"]
      O["Agent 365 observability"]
      D["Defender XDR Streaming API"]
      P["Purview Management Activity API"]
      R["Graph: agent registry"]
    end
    E --> EH1[("Event Hub<br/>entra-agent-identity")]
    O --> EH2[("Event Hub<br/>agent365-otel-execution")]
    D --> EH3[("Event Hub<br/>defender-agent-security")]
    EH1 --> AD1["Adapter: identity"]
    EH2 --> AD2["Adapter: execution"]
    EH3 --> AD3["Adapter: security"]
    P --> AD4["Adapter: compliance (poller)"]
    R --> AD5["Adapter: inventory (poller)"]
    AD1 & AD2 & AD3 & AD4 & AD5 --> RAW[("Raw store<br/>unaltered, per plane")]
    AD1 & AD2 & AD3 & AD4 & AD5 --> CAN[("Canonical store<br/>common envelope")]
    CAN --> COR["Correlation service<br/>keys, no early dedup"]
    COR --> UI["Web UI + API"]
    UI --> AP["Approved-agent list<br/>(registry platform role, mock)"]
    UI --> GG["Policy and action<br/>(enforcement platform role, mock)"]
    GG -- "disable agent identity,<br/>revoke sessions" --> E
```

**What exists today:** the three Event Hubs, the five pollers and consumers, the normalizer, and the live viewer, all inside `viewer\server.py`. The raw store, canonical store, correlation service and action module are the stages below.

### Canonical envelope (target)

| Field | Meaning |
|---|---|
| `plane` | entra, execution, security, compliance, inventory |
| `sourceTable` | Original table or API |
| `eventTime`, `ingestTime`, `latencyMs` | When it happened, when it was stored, and the difference |
| `tenantId`, `agentId`, `blueprintId`, `agentType`, `userId` | Identity keys |
| `conversationId`, `invocationId` | Session and trace keys |
| `resource`, `action`, `outcome`, `severity`, `label` | What was touched, what happened, and the result |
| `rawRef` | Pointer to the raw record |

Prefer identifiers and metadata over prompt and response content. The open question is which identifiers appear in all five planes for the same transaction. The viewer already shows `AgentId` and `AgentBlueprintId` linking Entra and Agent 365 records; Stage B tests the rest with an agent you run.

### Build stages

| Stage | Goal | Proof gate |
|---|---|---|
| **A (done)** | Tenant readiness, plane smoke tests, live hosted viewer | Know which of the five planes deliver, with which fields and which identifiers match. Verdict and the two items left for later: [`FINDINGS.md`](FINDINGS.md) |
| **B (built)** | Landing zone with storage; one plane end to end (Entra): PostgreSQL raw and canonical stores, Entra adapter, API and UI ([`STAGE-B.md`](STAGE-B.md)) | An agent sign-in appears in the canonical store and the UI. Passed: an agent identity's own sign-in was stored with its agent and blueprint IDs about 3.5 to 5 minutes after it happened |
| **C (built)** | All five adapters with raw and canonical stores; run an SDK agent ([`STAGE-C.md`](STAGE-C.md)) | Five planes arriving for one scripted transaction. Passed: one agent identity had records in all five planes. Plane 3 is an inventory snapshot from hunting, not a detection |
| **D (built)** | Seeded agent estate, approved-agent list, correlation ([`STAGE-D.md`](STAGE-D.md)) | 20 scripted transactions joinable; the reconciliation reports every planted mistake. Passed: 20 of 20 transactions joined in all five planes (three planes exactly, two by agent), and 14 of 14 planted mistakes reported. A first run lost 3 transactions to the SDK's default sampler |
| **E (built)** | Containment loop: commands go back to Entra, Agent 365, Defender and Conditional Access through an approval-gated broker ([`broker/`](broker/README.md)), and three timed drills ([`STAGE-E.md`](STAGE-E.md)) | Drills S3 (tool outside the approved list), S4 (bulk export blocked by the MCP firewall) and S5 (prompt injection on a device) each ended with the identity disabled from the control plane, read back and timed. Passed: tool call to disabled in 62 s, prompt to disabled in 155 s, MCP block to disabled in 339 s (two minutes of that was a person approving). Still open: automatic link from a local agent to an identity, Purview DLP actions |
| F | DSPM for AI track, packaging, runbooks | Repository passes a hygiene scan; dry run of the plan |

The matching 30-day evaluation plan (`eval-plan-30-day/`) is tracked separately and is not part of this repo.

---

## Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `Operation cannot be completed without additional quota ... B1 VMs: 0` | The subscription has no B1 quota in that region. Set `ViewerPlanRegion` in `config.ps1` to another region (West US 3 worked) and re-run script 30. The plan can be in a different region from the resource group. |
| The page answers without asking you to sign in | Sign-in settings had not taken effect. Stop the app (`az webapp stop`), re-check `az webapp auth show`, redeploy. Script 30 turns sign-in on before deploying for exactly this reason. |
| Sign-in works but you get "AADSTS50105" or an access denied page | The user is not assigned to the `rcp-viewer-auth` enterprise app. Assign them (Entra admin center > Enterprise applications > rcp-viewer-auth > Users and groups). |
| `name 'ManagedIdentityCredential' is not defined` in a tile | An old copy of `server.py`. Redeploy the current one. |
| Entra tile stays empty | No agent or app change in the lookback window. Create or modify a test agent. Check the diagnostic setting exists and targets the `entra-agent-identity` hub. |
| Defender tile shows only Device tables | The alert and behavior tables are not ticked in the streaming setting (Part 2). |
| Purview tile says "waiting for data" | Content can take up to 12 hours after a subscription first starts. Subscriptions belong to the calling app, so the hosted identity starts its own. |
| Purview records are all dropped as "outside scope" | The feed is tenant-wide and your `AgentPatterns` match nothing yet. Widen the patterns. |
| Registry tile shows `agentRegistry API (being retired): HTTP 502` | Expected. Microsoft is replacing the Graph agentRegistry APIs with the Agent 365 registry. The viewer lists agents from the package catalog instead (`agent packages shown`), plus agent identities. See `FINDINGS.md`. |
| Role grant fails with `Insufficient privileges` | The signed-in account needs Privileged Role Administrator or Global Administrator to grant application roles. |
| A Graph call returns 403 "Missing application roles" right after you granted a role | The platform caches managed identity tokens per resource name for up to a day, so a token cached before the grant lacks the role. Ask for the resource under a name that has no cache entry yet (for example the Graph application ID `00000003-0000-0000-c000-000000000000`, or a trailing slash), as the alert and GSA calls in `server.py` do. |
| Event Hubs read fails with 401/403 | The identity needs **Azure Event Hubs Data Receiver** on each hub, and a new assignment can take a few minutes to propagate. Restart the app after it applies. |
