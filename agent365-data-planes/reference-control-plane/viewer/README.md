# Reference Control Plane viewer

A small read-only web page that shows the five Agent 365 data planes arriving. It is the first piece of the Reference Control Plane UI (see [../README.md](../README.md)). It shows live data from the evaluation tenant (test agents only, no customer data).

## What it does

- Reads three Event Hubs: Entra (`entra-agent-identity`), Agent 365 observability (`agent365-otel-execution`) and Defender XDR (`defender-agent-security`).
- Polls the Office 365 Management Activity API (Purview audit) and Microsoft Graph (agent identities and the registry).
- Normalizes each record into one envelope (plane, source, event time, arrival time, action, agent, outcome, keys, raw record). Records from different planes are kept side by side and are not merged.
- Shows a tile per plane (state, record count, median delay, API status) and a time-ordered feed. Click a row for the raw record and its identifiers. Click an identifier to filter the feed to everything that carries it.
- Masks tenant, subscription and resource names at output, using the `mask` rules in the config.

## Run

1. Install Python 3.10 or later and `pip install azure-eventhub azure-identity`.
2. Sign in with the Azure CLI (`az login`) as a user who has the **Azure Event Hubs Data Receiver** role on the namespace.
3. Copy `config.example.json` to a location outside any shared folder, fill it in, and set `RCP_CONFIG` to its path.
4. Run `run-viewer.cmd` (or `python server.py`) and open http://127.0.0.1:8750.

The server binds to localhost only and has no write operations.

## Config notes

| Key | Purpose |
|---|---|
| `purviewScope` | The audit feed is tenant-wide. Only records matching these patterns (agent ids, names, users) are kept. |
| `agentRegex` | Records matching this pattern are flagged as agent activity. The page opens with "Agent activity only" on. |
| `inventoryNameFilter` | Only agent identities whose name matches are shown in the registry plane. |
| `probeCredsFile` | Optional app registration credentials for the Purview and Graph pollers. Keep outside synced or shared folders. |
| `mask` | Regular expressions replaced in every API response. |

## Known behavior

- Plane 2 (observability): the direct export to a customer Application Insights is unconfirmed. Execution spans (workload `Agent365`) arrive through the Purview audit feed and are shown in plane 2 when they match the scope.
- Plane 5: the `agentRegistry` Graph API returns HTTP 502 in the test tenant (it is being replaced by the Agent 365 registry). The viewer lists agents from the Copilot package catalog (`/beta/copilot/admin/catalog/packages`, `CopilotPackages.Read.All`) and from agent identities. The tile shows the live status of each.
- Purview audit content can take up to 12 hours to appear after a subscription is first started.

## Hosted copy (Azure App Service)

The same `server.py` runs in Azure when the platform provides a managed identity (it detects `IDENTITY_ENDPOINT`), so nothing is stored in the code or the app.

- **Host:** App Service (Linux, B1, Python 3.12) with a system-assigned managed identity. Startup command: `python server.py`. Settings: `RCP_CONFIG_JSON` (the same config as the local file, without `probeCredsFile` or `port`), `SCM_DO_BUILD_DURING_DEPLOYMENT=true`, `WEBSITES_PORT=8000`.
- **Global Secure Access traffic:** if your tenant uses GSA with an MCP firewall policy, the viewer reads `GET /beta/networkAccess/logs/traffic` (application role `NetworkAccess.Read.All`) and shows one row per agentic MCP call in plane 1: allow or block, the tool, the policy rule, the agent type, and the user, device and connection keys. Filter on `MCP BLOCK` to see the blocks. The same logs did not arrive through the Entra diagnostic category (see `../FINDINGS.md`).
- **Alert details:** in the record drawer, an alert row shows **Open this alert in the Defender portal** and **Load alert details (Graph)**. The button calls `/api/alert`, which reads the alert and its evidence from the Graph security API (`SecurityAlert.Read.All`, read-only). The alert description can contain the prompt text (see `../FINDINGS.md`), so it loads only when someone clicks. To use it: filter the feed (for example search "prompt injection"), click an alert row to open the drawer, then click **Load alert details (Graph)**. The alert description, with the prompt text, appears at the top. Rows from AlertEvidence, AlertInfo and BehaviorInfo that mention an agent or a prompt injection show under the default "Agent activity only" filter. The portal link carries the tenant ID in its address but the page never displays it.
- **Event Hubs:** the identity holds `Azure Event Hubs Data Receiver` on the three hubs only.
- **Graph and Purview:** the identity has the app roles `AgentIdentity.Read.All`, `AgentInstance.Read.All`, `AgentIdentityBlueprint.Read.All`, `AgentCollection.Read.All`, `AgentRegistration.Read.All`, `IdentityRiskyAgent.Read.All`, `CopilotPackages.Read.All`, and on Office 365 Management APIs `ActivityFeed.Read` and `ActivityFeed.ReadDlp`. The viewer starts its own audit subscriptions on first run (they belong to the calling app, and content can take up to 12 hours to appear).
- **Access:** Entra sign-in through App Service Authentication, with "assignment required" on the sign-in app so only assigned users get in.
- **Empty planes:** a plane with no records shows its stage from `stageNotes` in the config, and switches to live on its own once data arrives.
- **Deploy:** run `..\scripts\30-deploy-viewer.ps1`. It creates the app, identity, role assignments, sign-in and zip deploy in one go.
