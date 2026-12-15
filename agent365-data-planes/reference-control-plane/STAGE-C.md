# Stage C: all five planes into one control plane, for one scripted transaction

Stage B stored the Entra plane. Stage C adds the other four, runs an agent built on the Agent 365 SDK, and checks the gate:
**one scripted transaction leaves a record in every plane, and the control plane shows them for the same agent.**

```
plane 1  Entra diagnostic export ---------> Event Hub ----> entra adapter ------+
plane 2  agent spans -> Application Insights -> Log Analytics export -> Event Hub -> execution adapter -+
plane 3  Defender streaming (alerts, detections) -> Event Hub -> security adapter; AgentsInfo via advanced hunting -----+--> raw store + canonical store
plane 4  Purview audit feed (Management Activity API) -> compliance poller --------------------------------+      -> API -> UI
plane 5  Graph (agent identities, Copilot package catalog) -> inventory poller -----------------------------+
```

## What gets built

| Piece | Where | Notes |
|---|---|---|
| Shared framework | [`adapters/common.py`](adapters/common.py) | The same contract for every plane: read, keep the record unaltered (raw), map to the envelope (canonical). Each plane is a source plus a `mapping.py` |
| Plane 2 mapping | [`adapters/execution/`](adapters/execution/) | Application Insights span rows. **Prompts and tool arguments are removed before storage** (see Content) |
| Plane 3 mapping and hunting poller | [`adapters/defender/`](adapters/defender/) | Alerts, evidence, behaviors and antivirus detections from the stream. The agent inventory (`AgentsInfo`) comes from an advanced hunting poller every 5 minutes (see Limits). Device and email tables are skipped |
| Plane 4 poller and mapping | [`adapters/purview/`](adapters/purview/) | Management Activity API, scoped to your agents with `RCP_AGENT_REGEX` |
| Plane 5 poller and mapping | [`adapters/registry/`](adapters/registry/) | Agent identities and the Copilot package catalog |
| Infrastructure | [`infra/main.bicep`](infra/main.bicep) | Consumer groups and roles on the Defender and execution hubs, Log Analytics workspace, Application Insights, and the export rule to the execution hub |
| Test agent | [`sdk-agent/agent.py`](sdk-agent/agent.py) | An Agent 365 SDK agent with no model and no data. It signs in as its own agent identity and emits `invoke_agent` and `execute_tool` spans |
| Coverage view | [`ui/`](ui/) | Pick an agent and see which planes hold records for it, with first and last record and the delays |
| Re-read helper | [`infra/purge-plane.py`](infra/purge-plane.py) | Deletes one plane's stored records and resets its read position, or, with `--feed loganalytics`, only the Entra records that came through the Log Analytics route and nothing else (the web app's role cannot delete, on purpose) |

## Prerequisites

Everything from Stage B, plus:
- A Defender streaming setting on the Event Hub that includes the agent inventory table. The portal category is `AIAgentsInfo`; hunting calls the table `AgentsInfo`. Add it in the portal (Streaming API, edit the setting) or with `POST https://api.security.microsoft.com/api/dataexportsettings` with the full settings body. A `PATCH` or `PUT` returned 405, and the `POST` took effect after about 20 seconds. Save the current settings first so you can revert.
- In `config.ps1`: `WorkspaceName` and `AppInsightsName`. The workspace is created in the Event Hubs namespace's Region (a Log Analytics export can only reach a namespace in its own Region).
- Python 3.10 or later for the test agent. `pip install microsoft-opentelemetry azure-monitor-opentelemetry` worked through a corporate feed; this SDK replaced the older `microsoft-agents-a365-observability-*` packages, which the Learn samples still show.

## Run it

```powershell
cd scripts
.\50-deploy-core.ps1          # infrastructure, roles, database, code (about 10 minutes, safe to run again)
```

The script grants the web app's identity `AgentIdentity.Read.All`, `CopilotPackages.Read.All`, `ThreatHunting.Read.All` and the Purview feed roles (read-only), and saves the Application Insights connection string to `%USERPROFILE%\.rcp\appinsights.txt` (outside the repo). If you build in more than one tenant, set `AppInsightsFile` in `config.ps1` to a different file for each, or the second build overwrites the first's.

Then run the transaction:

```powershell
cd ..\sdk-agent
python -m venv .venv ; .\.venv\Scripts\pip install microsoft-opentelemetry azure-monitor-opentelemetry
$env:AGENT365_OBS_TENANT_ID = '<tenant id>'
$env:AGENT365_OBS_AGENT_ID = '<agent identity client id>'
$env:AGENT365_OBS_BLUEPRINT_CLIENT_ID = '<blueprint client id>'
$env:A365_GENERATED_CONFIG = '<path to a365.generated.config.json>'     # or set AGENT365_OBS_BLUEPRINT_CLIENT_SECRET
$env:APPLICATIONINSIGHTS_CONNECTION_STRING = (Get-Content $env:USERPROFILE\.rcp\appinsights.txt)
.\.venv\Scripts\python agent.py --turns 3 --session rcp-tx-001
```

Open the UI, choose the agent in **Agent coverage**, and read the table. Plane 3 needs the agent to change state (the inventory table writes a snapshot when an agent changes), and plane 4 needs patience (see the delays below).

## Gate result

The scripted transaction ran as one registered agent identity (session `rcp-tx-001`, then a reversible package block and unblock through the broker). The coverage view for that one agent ID showed all five planes:

| Plane | Source table | Records for the agent | Delay measured |
|---|---|---|---|
| 1 Entra | `ServicePrincipalSignInLogs` | 5 | Event to hub about 264 s |
| 2 Execution | `AppDependencies` (spans) | 12 | Event to hub about 6 s; the agent's spans are stored a few seconds later |
| 3 Defender | `AgentsInfo` (hunting) | 8 snapshots; one about 75 s after the state change | Snapshot written 75 s after the change; the poller adds up to 5 minutes |
| 4 Purview | `Agent365` audit records | 6 | Median about 83 s to the feed for this agent (6 records). The tenant-wide median over a day was about 2.8 hours |
| 5 Registry | `agentIdentity`, `agentPackage` | 2 | Snapshot, no event delay |

**Passed**, with the plane 3 caveat in Limits.

## Content

The Agent 365 SDK puts what people typed into the span (`gen_ai.input.messages`) and what a tool was given (`gen_ai.tool.call.arguments`). The control plane does not keep it: the execution adapter removes those attributes before the raw record is written, and notes which keys it removed (`_redactedKeys`). Identifiers, timings and tool names stay. Set `RCP_STORE_CONTENT=true` only if the data owner has decided to keep content (`StoreContent = $true` in `config.ps1`, then run `50-deploy-core.ps1`).

### Showing prompts (content storage on)

With content storage on, the control plane shows what people typed:
- **Tags.** In the event list an agent record carries an **Agent** tag, and a record that carries a prompt also carries a **Prompt** tag. The Prompt tag shows even when content storage is off (then the drawer says the text is not stored), so you can see which records had a prompt.
- **Text.** Opening a record shows the prompt (and the response and tool arguments when the span carries them) above the canonical and raw records. Opening a transaction shows the prompt that started it. Opening a record is already written to the access log before it is returned.
- **Which planes.** Plane 2 (the agent's own spans) carries the text of SDK agents. Microsoft 365 Copilot prompts and responses come from a separate reader, the Copilot interaction export API, and Copilot Studio conversations from the Dataverse conversation transcripts (both below). The Purview audit records (`Agent365`, `CopilotInteraction`) hold identifiers, tool names and timings but no prompt text; per Microsoft the text for Purview-covered interactions is in DSPM Activity Explorer and eDiscovery (the user's mailbox), which this control plane does not read. Defender holds the text only for what it blocks. GSA records the MCP tool, not the text.
- **Existing records.** Records stored before the switch had their text removed. They show the Prompt tag after a re-read of the plane from the raw store (`POST /api/remap?plane=execution`), with "text not stored". Only spans received after the switch have text.
- **Cost of turning it on.** The text of prompts and answers, and anything a person pastes into them, now sits in the database. Treat the database and its access log accordingly, and decide with the data owner, as the design says.

### Microsoft 365 Copilot prompts (Copilot interaction export API)

An optional reader in [`adapters/copilot/`](adapters/copilot/) calls `GET /copilot/users/{id}/interactionHistory/getAllEnterpriseInteractions` in Microsoft Graph for the people you name and stores each message as a compliance-plane record (source `CopilotInteractionExport`, agent type *Microsoft 365 Copilot*). It is off until you name people.

- **Turn on.** Set `CopilotUsers = @('<upn>', ...)` in `config.ps1` and run `50-deploy-core.ps1`. It sets `RCP_COPILOT_USERS` and grants the app's managed identity the application role `AiEnterpriseInteraction.Read.All` (admin consent; delegated access is not supported). Nothing is read for anyone not listed, so keep the list to people who agreed. Each person needs a Microsoft 365 Copilot licence with the Graph-grounded chat service plan.
- **Text.** Stored only when `RCP_STORE_CONTENT=true`, like the agent spans; otherwise the record keeps identifiers, times, app and what Copilot used, and still carries the **Prompt** tag. Opening a record shows the prompt or the response above the canonical and raw records and is written to the access log.
- **What arrives.** Apps seen: BizChat, Teams proactive chat and task chat. A user prompt is one record; Copilot's answer arrives as many `aiResponse` records for one request (progress and reasoning steps, then the final answer), so expect about ten to a hundred response records per prompt. Group them by the request ID (the record's invocation ID); the **Copilot requests** view below does. Some prompts have no response at all (see below).
- **One message, one copy.** The API gives a response's attachment a new random ID on every read (`attachmentId`, and the same value in the body's `<attachment id="...">` tag). The raw store keys a record by its content, so a message that sat in the re-read window was stored again on every poll: in the test tenant 7 messages accounted for 416 of 499 stored rows (four of them were stored 99 times), so 409 rows were copies. The reader now numbers the attachments before the record is keyed, so a message is stored once, and the Copilot requests view keeps only the newest copy of a message that was stored more than once (the older copies stay in the database).
- **Limits.** One call per user, so the people are listed by name (no tenant-wide read). No change feed: each poll (`RCP_COPILOT_POLL_SECONDS`, default 300) re-reads from ten minutes before the newest record and the raw store ignores duplicates. The API requires both a lower and an upper `createdDateTime` bound. It does not return Copilot Studio agent conversations (the Dataverse reader below does).
- **Token note.** The poller asks for its Graph token with the resource `https://graph.microsoft.com//.default` (trailing slash) so a managed identity token cached before the role was granted is not reused.

### Copilot requests: one row per request

The **Copilot requests** button opens one row per request, Microsoft 365 Copilot and Copilot Studio together (`GET /api/copilot/requests`; a filter for the source, the time window and a search over person, prompt, answer and conversation). A row shows when it started, the person, the app and agent, the prompt, the answer, the number of progress steps, the time from the prompt to the last record, and how the Purview audit record matched (next section). Opening a row (`GET /api/copilot/request`) shows the prompt, the answer, the Purview audit record with the messages it lists, and every message of the request in time order. The list and each opened request are written to the access log before anything is returned (category `view-content`, with the request ID as the target); the Access log has a "Copilot requests viewed" count per person.

- **Grouping.** Microsoft 365 Copilot: by the request ID (`requestId`). Copilot Studio: a reply belongs to the user message that its `replyToId` names, otherwise to the latest user message before it in time (the transcript is not always in time order, and a reply can name another activity such as an `f:` ID). Agent messages that come before any user message are stored but are not a request, so they are not a row.
- **The answer.** The last response with text that is not a progress note (a progress or reasoning note starts with a bold heading line). The notes are counted as steps. A multi-step Microsoft 365 task chat in the test tenant: 18 response records, 5 steps, 149 s from the prompt to the last record.
- **No response.** Some prompts have no response in the export API. When the Purview audit record of the request lists only the prompt (`Messages` has one entry, `isPrompt` true), the view says Copilot gave no response; six prompts in the test tenant were like that (a session of five prompts, and one more). If the audit record has not arrived, it says no response record has arrived yet.
- **The person and the agent.** Microsoft 365 Copilot names the agent (for example a declarative agent chosen in BizChat) only in the Purview audit record, so the agent comes from the linked record. A Copilot Studio transcript carries the person's object ID (`from.aadObjectId`) on their own messages; the reader resolves it to a sign-in name through Graph (`User.ReadBasic.All`).

### Linking to the Purview audit record

A Copilot interaction audit record (`CopilotInteraction`, Purview poller) has no session ID, but it names the conversation and, for Microsoft 365 Copilot, the messages. The Copilot requests view joins on that when it is read, so a record that arrives hours late joins the next time the view is opened. The Purview poller keeps these records for the people in `CopilotUsers` and for the agents your `AgentPatterns` match (the test configuration has `Copilot ?Studio`).

| Match | What matched |
|---|---|
| ● exact message | Microsoft 365 Copilot: the audit record's `CopilotEventData.ThreadId` is the export record's `sessionId`, and a message ID in `Messages` is the ID of one of the request's records |
| ◕ conversation, same time | the audit record names the same conversation (see below) and was written from a minute before to five minutes after the request |
| ◐ conversation | the same conversation, but not at that time, so it can belong to another request |
| ✕ none | no audit record for that conversation has arrived |

- **Microsoft 365 Copilot.** `ThreadId` (`19:...@thread.v2`) equals the export API's `sessionId`, and the audit record's `Messages[].Id` equals the export record's `id`. In the test tenant all 16 requests inside the feed's window matched on the exact message.
- **Copilot Studio.** The audit record carries two conversation values: `ThreadId` (the Teams chat, `19:...@thread.v2`) and `ConversationId` (the channel conversation the agent sees, `a:...`). The transcript is named after the second, so that is the join key (the mapping uses it for records with `AgentPlatform` `CopilotStudio`). The record lists no message IDs (`MessageIds` is empty), so a Copilot Studio request can match at best on conversation and time. All 102 requests in the test tenant did.
- **Reach.** The Purview poller reads the last 23 hours of the audit feed whenever it starts, so a request older than that shows no match even if Purview holds the record.

### Copilot Studio conversations (Dataverse conversation transcripts)

The export API does not return Copilot Studio agents. Copilot Studio writes each conversation to the `conversationtranscript` table of the agent's Dataverse environment. A third reader, [`adapters/copilot/studio.py`](adapters/copilot/studio.py), reads that table through the Dataverse Web API and stores one compliance-plane record per message (source `CopilotStudioTranscript`, agent type *Copilot Studio*; the person's messages carry the **Prompt** tag). It is off until you set both an environment and an agent.

- **Access, least privilege.** The control plane's managed identity must be an **application user** of the environment and hold **one** role, **Bot Transcript Viewer**. That role reads the transcripts of every agent in the environment and nothing else; it cannot even read the agent (`bot`) table, which is why the agents are named by ID below. Add the application user in the Power Platform admin center (the environment, Settings, Users + permissions, Application users, New app user, the web app's app ID, role Bot Transcript Viewer). Do not use the Power Platform admin API call that adds an application user: it gives System Administrator. [`scripts/56-dataverse-app-user.ps1`](scripts/56-dataverse-app-user.ps1) finds the application user, prints its roles, and, run as a System Administrator of the environment, repairs them to exactly that one role. In the test tenant the sign-in used for setup (a Power Platform admin without a Dataverse role) could not change roles, so a temporary application user with System Administrator made the change; it was then deleted in Entra and disabled in Dataverse (it still shows as a disabled application user, which Dataverse does not let you delete).
- **Turn on.** In `config.ps1` set `DataverseUrl = 'https://<org>.crm.dynamics.com'` and `CopilotStudioBots = @('<agent id>', ...)`, then run `50-deploy-core.ps1` (it sets `RCP_DATAVERSE_URL` and `RCP_COPILOT_STUDIO_BOTS`). Nothing is read for an agent that is not listed; the server filters the query by agent. The ID is the one in the agent's Copilot Studio address (`.../bots/<id>/...`), the same ID that ends `PlatformAgentId` in its Purview audit records. It is not the `BotId` in the transcript's metadata, which differs.
- **Text.** Stored only when `RCP_STORE_CONTENT=true`, like the other readers; otherwise the record keeps identifiers, times and channel and still carries the Prompt tag. An adaptive card's text blocks count as text.
- **Delay.** Microsoft writes a conversation to its transcript record after 30 minutes without activity (a resumed conversation gets a new record with the same name; a transcript over 1 MB is split), so a conversation appears here at least half an hour after its last message, and up to one poll (`RCP_COPILOT_STUDIO_POLL_SECONDS`, default 300) later. Each poll reads the transcripts that changed since the last one, with a ten-minute overlap, and starts 24 hours back after a restart. A message already stored is ignored.
- **Not in the transcripts.** Microsoft does not write transcripts for agents in developer environments or Dataverse for Teams environments, answers that use a SharePoint knowledge source are replaced by `REDACTED`, and Dataverse deletes transcripts after 30 days by default.
- **Seen in the test tenant.** One Teams agent, 19 people: 255 messages (102 prompts, 153 responses) in 24 hours. The activity carries both `timestamp` (epoch seconds) and `timestampMs`; the person's own messages carry `aadObjectId`; the agent's reply names the person's message in `replyToId`, except some replies (a connection-manager card, for one) that name an `f:` ID. Failures of this reader are shown under its own name, `copilot-studio`, in `/api/status`, and do not mark the compliance plane as failed.


If a plane has already stored something it should not have, fix the rule, then:
```powershell
python infra\purge-plane.py --host <db host> --admin <your upn> --plane execution   # needs a temporary database firewall rule for your IP
az webapp restart -g <rg> -n <app>                                               # the adapter re-reads from the source
```
The source must still hold the records (an Event Hub keeps them for its retention period).

## Limits

- **Plane 3 does not arrive by stream.** With the `AIAgentsInfo` streaming category enabled, the Event Hub still carried only device and email tables; no `AgentsInfo` rows and no alerts arrived for the agent. The same data is available in advanced hunting as `AgentsInfo`, so the control plane polls hunting (`RCP_DEFENDER_HUNTING=true`, role `ThreatHunting.Read.All`). Alerts and detections still use the stream.
- A benign transaction does not make Defender write an alert. Plane 3's record for an agent is its **inventory snapshot**, written when the agent changes. Say so when you show it; do not count it as a detection.
- The coverage view joins on the agent identity ID. A span's `execute_tool` child carries no agent ID, so only the `invoke_agent` span matches; the tool span is reached through the shared trace ID. Following the whole trace across planes is Stage D ([`STAGE-D.md`](STAGE-D.md)).
- Local agents (such as Claude Code) have no Entra agent identity, so they appear in plane 3 by device and user, not by agent ID.
