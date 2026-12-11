# Stage B: landing zone and the Entra plane end to end

Stage B is the first piece of the Reference Control Plane that **stores** data. Stage A only watched the planes arrive. Stage B puts the Entra plane through the whole path:

```
Entra diagnostic setting -> Event Hub (entra-agent-identity) -> Entra adapter -> raw store + canonical store -> API -> UI
```

That is the default route. [An alternative](#an-alternative-the-entra-logs-through-log-analytics) replaces its first two steps with a Log Analytics workspace and a reader that polls it; the rest is the same.

Gate: **an agent sign-in appears in the canonical store and the UI.**

## What gets built

| Piece | Where | What it does |
|---|---|---|
| Landing zone | [`infra/main.bicep`](infra/main.bicep) | PostgreSQL Flexible Server (Burstable B1ms, Microsoft Entra sign-in only, password sign-in off), a consumer group on the Entra hub, and a web app with a managed identity that holds Event Hubs Data Receiver on that hub only |
| Schema | [`schema/001_init.sql`](schema/001_init.sql) | `raw_event` (records exactly as received), `canonical_event` (the common envelope), `adapter_state` (resume point and plane state) |
| Entra adapter | [`adapters/entra/`](adapters/entra/) | Reads the hub through its own consumer group, writes the raw record and the canonical record, resumes after a restart, ignores duplicates |
| API and UI | [`ui/`](ui/) | FastAPI. Plane state, counts, delay, an agent filter, and a drawer that shows the canonical record next to the raw one |
| Database setup | [`infra/init-db.py`](infra/init-db.py) | Creates the schema and a database role for the web app's identity (read, insert and update on the tables; no delete, no schema changes) |
| Deploy | [`scripts/50-deploy-core.ps1`](scripts/50-deploy-core.ps1) | Sign-in app, Bicep, database setup, zip deploy. Safe to run again |
| Proof helper | [`scripts/60-agent-signin.ps1`](scripts/60-agent-signin.ps1) | Makes a registered agent identity sign in as itself |

No password or key is stored anywhere. The web app signs in to PostgreSQL and to Event Hubs with its managed identity.

## Prerequisites

- Stage A landing zone (scripts 10 and 30) so the resource group, Event Hubs, the Entra diagnostic setting and the App Service plan exist.
- **The App Service plan must be Basic or higher.** A Free (F1) plan cannot run an always-on adapter: no Always On, and a daily CPU limit. Check with `az appservice plan show -g <rg> -n asp-rcp-viewer --query sku.name`, and upgrade with `az appservice plan update --sku B1` (about 13 USD a month).
- Azure CLI signed in as an Owner or Contributor who can also create app registrations.
- `az bicep install`, and Python with `pip install "psycopg[binary]"` on the machine that runs the script.
- In `scripts\config.ps1`: `CoreApp`, `PostgresName`, `PostgresSku`, and `PostgresRegion` (see the next point).
- **Check the database SKU in your Region.** Burstable SKUs are restricted per subscription, and `az postgres flexible-server list-skus` does not show the restriction: B1ms was listed in four Regions and refused (`SkuNotAvailable`) in three of them. The database can live in a different Region than the web app (`PostgresRegion`); find one that works with a throwaway server first.

## Run it

```powershell
cd scripts
.\50-deploy-core.ps1
```

The script is safe to run again, and a full unattended run on the existing environment took about 10 minutes and finished with exit code 0 (sign-in app, Bicep, database role and schema, code deploy, sign-in check). It was not tested from an empty resource group.

The first start takes a few minutes. The adapter reads the last 24 hours of Entra records, so the first screen is the backlog, then it goes live. In a new tenant the backlog can include events up to 12 hours older than the diagnostic setting itself, which show as a 12-hour delay to the hub (see [`FINDINGS.md`](FINDINGS.md), "A second tenant").

## Prove the gate

1. Register an agent (Stage A, Part 3), then make it sign in as itself:
   ```powershell
   .\60-agent-signin.ps1 -ConfigPath <path to a365.generated.config.json> -TenantId <tenant id>
   ```
2. In the UI, leave **Agent records only** ticked. The sign-in shows as `ServicePrincipalSignInLogs`, agent type `agenticAppInstance`, with the agent's object ID and the blueprint ID filled in. Open the row to see the canonical record beside the raw one.

## What the Entra records look like (from the test run)

| Record | `agent.agentType` | `agent_id` | `blueprint_id` |
|---|---|---|---|
| Agent identity signs in (token for Microsoft Graph) | `agenticAppInstance` | the identity's object ID (equals `servicePrincipalId` and `appId`) | `agent.parentAppId` |
| The agent's blueprint signs in (token exchange) | `agentIdentityBlueprintPrincipal` | the blueprint principal's object ID | its own `appId` |
| Agent identity or blueprint created or changed (audit) | on `targetResources[].agentType` | `targetResources[].id` | `targetResources[].blueprintId` |

`clientCredentialType` tells the two sign-ins apart: the blueprint uses `clientSecret`, the agent identity uses `federatedIdentityCredential`.

## Delay, measured honestly

The UI shows two delays, because one number hides where the time goes:

- **To hub**: activity time to the moment the Event Hub received the record. This is Entra's own export delay.
- **Stored**: activity time to the moment the control plane stored it. After a restart the adapter catches up on a backlog, so read this column for live records only.

The tiles show Entra's median and 95th percentile delay to the hub, and the control plane's own delay counted only for records stored while live.

## Volume and cost

**Measured in the test tenant** (the last 24 hours of the Entra export, 17 Nov; the `/api/volumes` endpoint returns these numbers for your own tenant):

| Source | Records a day | Stored payload |
|---|---|---|
| `NetworkAccessTrafficLogs` (Global Secure Access) | 2,316 (69%) | 5.0 MB |
| `NonInteractiveUserSignInLogs` | 676 | 2.8 MB |
| `AuditLogs` | 143 | 0.25 MB |
| `ManagedIdentitySignInLogs` | 123 | 0.3 MB |
| `ServicePrincipalSignInLogs` | 60 | 0.16 MB |
| `SignInLogs` | 42 | 0.18 MB |
| **Total** | **3,360** | **8.7 MB** |

- The database held **3,969 records in 25 MB**, indexes included: about **6 KB per record** (raw plus canonical plus indexes). At this tenant's rate that is about 20 MB a day, so the 32 GB disk lasts years. Storage is not the cost driver here.
- To size another tenant, multiply its records a day by 6 KB. One million records a day is about 6 GB a day.
- `NetworkAccessTrafficLogs` is more than two thirds of the records and says nothing about agent identities. Leave it out of the store with `CoreSkipSources = 'NetworkAccessTrafficLogs'` in `config.ps1` (it is dropped before it is written; the Event Hub still carries it).

**Monthly cost, approximate list prices (verify in the Azure pricing calculator for your Region and agreement):**

| Item | Approx. per month |
|---|---|
| PostgreSQL Burstable B1ms, 32 GB, 7-day backup | 16 to 20 USD |
| App Service plan B1 (shared with the viewer and the broker) | 13 USD |
| Event Hubs Standard, 1 throughput unit (existing, Stage A) | about 22 USD, ingress is a few cents at this volume |
| **Stage B adds** (database plus the plan upgrade) | **about 30 to 33 USD** |
| **Whole evaluation environment** | **about 50 to 55 USD** |

The cost is almost entirely fixed: it does not grow with this tenant's volume. Defender device tables, if you stream them, are a separate and much larger driver (see Stage A). Delete the resource group (`scripts\90-teardown.ps1`) when you pause for more than a few days.

## An alternative: the Entra logs through Log Analytics

The default route sends the Entra logs through an Event Hub. An Entra diagnostic setting can also write to a **Log Analytics workspace**, and the control plane can read the Entra tables from there. Use it if you would rather query the Entra logs with KQL next to your other tables, or cannot use an Event Hub for them. It was built in the second test tenant on the belief that a policy there had made the Event Hub route impossible (Event Hubs key authentication was forced off); that belief was wrong, the Event Hub route delivered, and this route was not needed ([`FINDINGS.md`](FINDINGS.md), "A second tenant"). Both routes work.

```
Entra diagnostic setting -> Log Analytics workspace (Entra tables) -> Entra reader (polls) -> raw store + canonical store -> API -> UI
```

- **Turn it on.** Set `EntraSource = 'loganalytics'` in `config.ps1` and run `50-deploy-core.ps1`. It passes `entraSource` to the template, which sets `RCP_ENTRA_SOURCE` and `RCP_ENTRA_WORKSPACE_ID` on the web app and gives its identity **Log Analytics Reader on that workspace only**; then it creates the diagnostic setting `rcp-eval-entra-loganalytics` to the workspace with the same seven categories. The core no longer reads the Event Hub setting from script 10, but the viewer does, so keep that setting if you run the viewer.
- **Switching back to the Event Hub.** Set `EntraSource = 'eventhub'` (or remove the line) and run `50-deploy-core.ps1`. The template stops granting the role and sets `RCP_ENTRA_SOURCE` back, but removes nothing it created before. Both routes feeding one store count every event twice, so three things are done by hand: delete the workspace setting (`DELETE https://management.azure.com/providers/microsoft.aadiam/diagnosticSettings/rcp-eval-entra-loganalytics?api-version=2017-04-01`); delete the app's Log Analytics Reader role on the workspace; and remove the rows the workspace route stored with `python infra\purge-plane.py --host <db host> --admin <your upn> --plane entra --feed loganalytics` (it needs a temporary database firewall rule for your IP, and it keeps the rows the hub supplied and the read position). Before the purge, check that every stored workspace row has a twin from the hub (same table and `properties.id`), or you lose the ones the hub did not carry. If the Entra plane had never read the hub, its first start reads the hub's last 24 hours.
- **What reads it.** [`adapters/entra/loganalytics.py`](adapters/entra/loganalytics.py) queries each Entra table (`AuditLogs`, `SigninLogs`, `AADNonInteractiveUserSignInLogs`, `AADServicePrincipalSignInLogs`, `AADManagedIdentitySignInLogs`, `AADRiskyAgents`, `AADAgentRiskEvents`) every `RCP_ENTRA_POLL_SECONDS` (default 120) and turns each row into the record an Event Hub export would have carried, so [`adapters/entra/mapping.py`](adapters/entra/mapping.py) is unchanged and the raw store holds the same shape for both routes.
- **What to know about it.**
  - It reads by **ingestion** time, because a row can reach the workspace long after the event. It reads the last ten minutes again on each poll, since a row becomes queryable a little after it is stamped; a row it has already seen is skipped, and the raw store ignores one it already holds.
  - One query per table. A `union` renames a column that has different types in different tables (`Agent` is dynamic in `SigninLogs` and a string in the other sign-in tables), and a table that does not exist in your cloud must not stop the rest.
  - `TenantId` in these tables is the **workspace's** ID; the Entra tenant is `AADTenantId`.
  - A column that holds JSON text (the agent fields, `TargetResources`, `InitiatedBy`) is parsed into the object the mapping expects.
  - It does not carry `NetworkAccessTrafficLogs`, which the Event Hub route can.
- **Cost.** Workspace ingestion is billed by volume. At the volume measured in the first tenant once the Global Secure Access traffic is left out (about 1,000 records and 4 MB a day) it is cents a month at list price; check yours. The workspace keeps 30 days.
- **Delay.** Entra logs a sign-in a minute or two after it happens, the workspace has it 44 to 338 seconds after that, and the reader polls every two minutes (`RCP_ENTRA_POLL_SECONDS`). Measured from the event to the stored row: 277 seconds on average for non-interactive sign-ins, 334 for managed-identity sign-ins and 395 for one audit event, against 3.5 to 5 minutes for the Event Hub route in the first tenant and 164 and 219 seconds (two audit events) in the second. The UI's "To hub" figure, for this route, is the time to the workspace.
- **Self-test, with no database or tenant:** `python adapters/entra/selftest_loganalytics.py`.
- **Status.** Built, deployed and checked on real rows (sign-ins and an audit event) and against the real table schemas. Not seen on real data: the agent fields and the two agent risk tables, which only the offline test covers. A **new** diagnostic setting took 4.2 hours (to the workspace) and 5.3 hours (to the Event Hub) to deliver its first record. The workspace then carried only new events; the hub also carried events up to 12 hours older than that ([`FINDINGS.md`](FINDINGS.md), "A second tenant"). In the second tenant this route ran for about four hours and was then replaced by the Event Hub route.

## Limits

- The adapter, API and UI share one web app. That is simple, and fine for evaluation volumes. Split them when you scale.
- The control plane is open to the people assigned to its sign-in app. It shows tenant data. Keep that list short.
- Only the Entra plane is stored. The other four planes are Stage C.
- The page is served with `Cache-Control: no-store`. Without it a browser kept an old copy after an update and showed old labels against the new API.
- The adapter tile has four states: delivering (records in the last 30 minutes), up to date and idle, stalled (no poll for two minutes) and error.
