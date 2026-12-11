# Agent 365 observability: stream agent activity to your own Azure Monitor (and fan it out to Event Hub)

Microsoft Agent 365 collects activity from the agents in your tenant — runs, tool calls, model calls, timing, status and errors — and uses it to power the Microsoft 365 admin center, Microsoft Purview and Microsoft Defender. **Agent activity sync** (preview) is the feature that also sends a continuous copy of that activity, as OpenTelemetry (OTLP/HTTP) traces, to an **Application Insights** resource that *you* own in your own Azure subscription.

This demo builds that pipeline end to end, then adds one more hop that is not documented by the feature itself: a **diagnostic setting** on the Application Insights resource that fans the same data out to an **Azure Event Hub**, so any downstream consumer that already knows how to read an Event Hub — a SIEM, a custom viewer, a Function App, Microsoft Sentinel — can pick up agent activity without talking to Microsoft 365 Graph APIs at all.

| What it shows | Main products | Start here |
|---|---|---|
| Agent runs, tool calls and model calls from your tenant's agents arrive in your own Application Insights within minutes, queryable in Logs/Search, and the same events are mirrored to an Event Hub for any downstream consumer. | Microsoft Agent 365 (Agent activity sync, preview), Azure Application Insights (native OTLP ingestion, preview), Azure Monitor (Data Collection Rules and Endpoints), Azure Event Hubs, Azure RBAC | This guide |

---

## 1. Architecture

```
Agent 365 (your tenant's agents)
   │  OpenTelemetry traces (OTLP/HTTP), continuous
   ▼
Application Insights  ──backed by──▶  Log Analytics workspace
   (OTLP support = On)                 (OTelSpans / OTelEvents / OTelResources,
   │                                    AppRequests / AppDependencies / AppTraces …)
   │  Diagnostic setting (Logs → Event Hub)
   ▼
Event Hub  ──▶  any downstream consumer (SIEM, Function, custom viewer, Sentinel …)
```

Two authorisations make this work, and missing either one is the most common failure mode:

1. **Agent 365 → your Application Insights.** Azure Monitor's native OTLP ingestion requires Microsoft Entra authentication. Agent 365's backend authenticates as a first-party service principal, **Agent365Observability** (in some tenants it still shows as **maven-prod**), which must hold the **Monitoring Metrics Publisher** role on the **Data Collection Rule (DCR)** behind your Application Insights resource. No role assignment, no data — the sync will save and "Test connection" can even pass, but nothing arrives.
2. **Your Application Insights → your Event Hub.** This is a completely ordinary Azure Monitor diagnostic setting. It needs an Event Hub namespace authorization rule (or, for a consumer app, an **Azure Event Hubs Data Receiver** role assignment on the namespace for whoever reads it downstream).

---

## 2. Prerequisites

- **Microsoft 365 role:** Global Administrator, to set up the sync in the Microsoft 365 admin center. (Microsoft's guidance: use the least-privileged role your tenant has available for this; Global Admin is called out as a "use only if nothing else works" option.)
- **Azure subscription role:** Contributor or Owner on the subscription or resource group where you create the Application Insights resource.
- **Data collection rule role:** Owner, User Access Administrator, or Role Based Access Control Administrator on the DCR, so you can grant Agent 365 the Monitoring Metrics Publisher role.
- **Licensing:** Agent activity sync works for first-party (Microsoft-built) agents without extra licensing. Syncing **third-party** agents' activity requires a Microsoft Agent 365 or Microsoft 365 E7 license assigned to at least one user in the tenant.
- An existing **Event Hub namespace** (or create one — it is one CLI command) if you want the Event Hub fan-out. The DCR/DCE and Application Insights resource alone are enough if you only want the Microsoft 365 → Azure Monitor half.
- This is a **preview** feature. Behaviour, role names and UI labels can change; re-check [Microsoft's current doc](https://learn.microsoft.com/microsoft-agent-365/admin/sync-agent-activity-azure-monitor) if something does not match this guide.

---

## 3. Design constraints — read before you build

1. **OTLP support can only be turned on when the Application Insights resource is created.** There is no "enable later" switch. If you have an existing Application Insights resource without it, you cannot retrofit it — create a new resource with **OTLP support = On** and point the sync at the new one. (You can still reuse an existing Log Analytics workspace and point the new resource at it — see step 4.1.)
2. **The traces endpoint has an exact, reserved stream name.** Whatever Data Collection Rule you end up with, the endpoint Agent 365 needs ends in `/streams/Microsoft-OTLP-Traces/otlp/v1/traces`. This is a virtual/alias stream that Azure Monitor's OTLP endpoint fans out internally into the DCR's underlying `Microsoft-OTel-Traces-Spans` / `-Events` / `-Resources` streams — do not hand-construct a different stream name by analogy with generic OTel Collector docs; copy the literal URL from the resource's **OTLP connection info** panel on its Overview page instead.
3. **The role assignment is on the DCR, not on the Application Insights resource.** When OTLP support is on, Azure auto-creates a **managed resource group** containing a Data Collection Endpoint and Data Collection Rule named `managed-<app-insights-name>-dce` / `-dcr`. Grant Monitoring Metrics Publisher there.
4. **Allow about 10 minutes after the role assignment before you trust a failure.** "Test connection" can succeed immediately (it is checking endpoint reachability, not necessarily full authorisation propagation), but actual trace delivery can lag the role assignment by several minutes.
5. **Up to 10 syncs per tenant.** If you already have 10, delete one you do not need or add conditions to an existing sync to route more agents through it instead of adding an 11th.
6. **Agent 365's own copy of this data is retained for 30 days and then deleted automatically**, regardless of what you do here. This pipeline exists specifically so *you* control retention, in *your* Log Analytics workspace, on your own terms.

---

## 4. Build it

### 4.1 Create an Application Insights resource with OTLP support

This step currently has to be done in the **Azure portal** — the OTLP-support checkbox at creation time is a portal-only experience; Azure CLI's `az monitor app-insights component create` does not expose it (as of this writing).

1. In the Azure portal, search **Application Insights** → **Create**.
2. Choose your subscription, resource group and a **Region** — this is where synced activity is stored, so pick one that meets your organisation's data-residency requirements. Give it a name, e.g. `<APP_INSIGHTS_NAME>`.
3. Set **OTLP support** to **On**.
4. Under **Workspace details**, either let Application Insights create new Log Analytics and Azure Monitor workspaces for you, or (if you already have ones you want this data to land in) set **Use managed workspaces** to **No** and pick your existing **Log Analytics Workspace** and **Azure Monitor Workspace** from the dropdowns.
5. **Review + create.** You cannot move an OTLP-enabled resource between resource groups or subscriptions afterwards, and you cannot opt back out of OTLP support once it is on — double-check the resource group and region before you click Create.
6. Confirm it worked: open the resource's **Overview** page. If you see an **OTLP connection info** field, OTLP support is on. If you do not see it, the resource was created without it — delete it and start again with the checkbox set.

### 4.2 Copy the traces endpoint

1. On the Application Insights **Overview** page, find **OTLP connection info** and select **Click to view**.
2. Next to **Traces Endpoint**, select **Copy to clipboard**. It looks like:
   ```
   https://managed-<app-insights-name>-dce-<suffix>.<region>-1.ingest.monitor.azure.com/dataCollectionRules/dcr-<id>/streams/Microsoft-OTLP-Traces/otlp/v1/traces
   ```
3. Note the `dcr-<id>` portion — you need to find the matching Data Collection Rule resource in the next step.

### 4.3 Grant Agent 365 permission to write to the data collection rule

1. Find the Data Collection Rule: it lives in an auto-created **managed resource group** named something like `ai_<app-insights-name>_<guid>_managed`, as a resource named `managed-<app-insights-name>-dcr`. (Its `immutableId` matches the `dcr-<id>` from the endpoint URL.)
2. Open it → **Access control (IAM)** → **Add** → **Add role assignment**.
3. **Role** tab: search for and select **Monitoring Metrics Publisher** → **Next**.
4. **Members** tab: **User, group, or service principal** → **Select members** → search for **Agent365Observability** (in some tenants this still shows as **maven-prod**) → select it.
5. **Review + assign**.

CLI equivalent, once you have the DCR's resource ID and the service principal's object ID (`az ad sp list --display-name "Agent365Observability" --query "[0].id" -o tsv`):

```powershell
az role assignment create `
  --assignee-object-id "<AGENT365OBSERVABILITY_SP_OBJECT_ID>" `
  --assignee-principal-type ServicePrincipal `
  --role "Monitoring Metrics Publisher" `
  --scope "<DCR_RESOURCE_ID>"
```

**Do not skip this.** Without it, no activity arrives in Application Insights — "Test connection" in the next step checks reachability, not this authorisation, so it can pass while this step is still missing.

### 4.4 Set up the sync in the Microsoft 365 admin center

1. Go to **admin.cloud.microsoft** → **Agents** → **Settings** → **Agent activity sync**.
2. Select **Set up storage**.
3. **Name**: something that tells this sync apart from others, e.g. `Azure Monitor sync`.
4. **Traces endpoint**: paste the URL from step 4.2.
5. Select **Test connection**. You should see *"Connection successful. Traces can be sent to this endpoint."* A failure here usually means the endpoint was mistyped or truncated, or the role assignment has not propagated yet — re-copy the endpoint and wait a few minutes before retrying.
6. (Optional) Under **Conditions**, restrict the sync to specific agents by **Agent name** or **Platform** (e.g. only Copilot Studio agents). No conditions = every agent in the tenant is synced.
7. (Optional) **Include prompts and responses** if you want full prompt/response content synced, not just metadata. This can contain sensitive information — make sure access to the destination Application Insights resource matches your organisation's privacy requirements before you turn it on.
8. **Save**. Activity typically starts arriving within a few minutes.

### 4.5 (Optional) Fan the same data out to an Event Hub

This half is a plain Azure Monitor diagnostic setting — nothing Agent-365-specific about it, which is exactly the point: once the data is in your Application Insights resource, it is just Azure Monitor data, and anything that can consume an Event Hub can consume it.

1. Create (or reuse) an Event Hub namespace and an Event Hub, e.g. `<EVENTHUB_NAMESPACE>` / `<EVENTHUB_NAME>`:
   ```powershell
   az eventhubs namespace create --name <EVENTHUB_NAMESPACE> -g <RESOURCE_GROUP> -l <REGION>
   az eventhubs eventhub create --name <EVENTHUB_NAME> --namespace-name <EVENTHUB_NAMESPACE> -g <RESOURCE_GROUP>
   ```
2. Find the categories available on your Application Insights resource:
   ```powershell
   az monitor diagnostic-settings categories list --resource "<APP_INSIGHTS_RESOURCE_ID>"
   ```
   The ones most relevant to agent traces are `AppRequests`, `AppDependencies`, `AppTraces`, `AppExceptions`, `AppEvents` (the classic Application Insights schema that OTLP spans/events map into) and `OTelResources` (OTel-native resource metadata).
3. Create the diagnostic setting:
   ```powershell
   az monitor diagnostic-settings create `
     --name "<DIAGNOSTIC_SETTING_NAME>" `
     --resource "<APP_INSIGHTS_RESOURCE_ID>" `
     --event-hub-rule "<EVENTHUB_NAMESPACE_RESOURCE_ID>/authorizationRules/RootManageSharedAccessKey" `
     --event-hub "<EVENTHUB_NAME>" `
     --logs '[{"category":"AppRequests","enabled":true},{"category":"AppDependencies","enabled":true},{"category":"AppTraces","enabled":true},{"category":"AppExceptions","enabled":true},{"category":"AppEvents","enabled":true},{"category":"OTelResources","enabled":true}]'
   ```
4. If a downstream app or service (not a human) needs to read the Event Hub — e.g. a Function App or a custom viewer with a managed identity — grant it the **Azure Event Hubs Data Receiver** role on the namespace:
   ```powershell
   az role assignment create `
     --assignee-object-id "<CONSUMER_MANAGED_IDENTITY_OBJECT_ID>" `
     --assignee-principal-type ServicePrincipal `
     --role "Azure Event Hubs Data Receiver" `
     --scope "<EVENTHUB_NAMESPACE_RESOURCE_ID>"
   ```
   This role is scoped to the namespace, not the individual Event Hub. It only grants the *ability to read*; the consumer still needs its own code (an Event Hubs SDK consumer client) to actually do so. A role assignment with nothing consuming it is a dead end that looks like it should work — check the consumer's own role assignments first if data appears in the Event Hub's metrics but not in whatever is supposed to be reading it.

---

## 5. Verify it worked

- **In the Microsoft 365 admin center:** the sync's row in **Agent activity sync** shows a **Status** (Success once data has flowed) and a **Most recent activity** timestamp instead of a dash.
- **In Application Insights:** go to **Search** to see a list of agent runs — select one to see **End-to-end transaction details** (the run, then each model call and tool call, with durations and token counts). Or go to **Logs** and run:
  ```kusto
  OTelSpans | where TimeGenerated > ago(1h) | take 20
  ```
- **In the Event Hub (if configured):** check the namespace's **Metrics** blade for **Incoming Messages** / **Incoming Bytes** climbing over time, or use the **Process data** / **Data Explorer** preview tooling in the portal to peek at a message.

---

## 6. Showing this to a customer or stakeholder

Once data is flowing, two practical options for putting it in front of someone else:

- **Live screen-share, during a call.** Application Insights' own **Search** view (end-to-end transaction details: the agent run, then each model call and tool call, with durations) is presentable as-is — no separate tooling needed. Simplest option, zero extra setup.
- **A lightweight read-only viewer, if people need self-serve access.** If you build a small app on top of this data (querying the Log Analytics workspace, or consuming the Event Hub), put it behind Entra ID authentication and make clear in the UI that it is read-only and shows non-production/test data only. Granting a specific person access then just means inviting them as a Microsoft Entra B2B guest in your tenant — no separate credential system needed, since the app's own authentication already requires nothing more than "is a signed-in, authenticated user."

Either way, be deliberate about what is actually visible: if you turned on **Include prompts and responses** in step 4.4, confirm whoever sees this data is someone who should see full prompt/response content before you share your screen or grant access.

---

## 7. Troubleshooting

| Symptom | Likely cause | What to do |
|---|---|---|
| "Test connection" fails in the Microsoft 365 admin center | Endpoint mistyped/truncated, or the role assignment has not propagated yet | Re-copy the traces endpoint from OTLP connection info; confirm the Monitoring Metrics Publisher role assignment is on the **DCR**, not the Application Insights resource itself |
| The sync saves and tests fine, but nothing shows up in Application Insights | Monitoring Metrics Publisher role is missing or very recent | Assign the role if missing, then wait about 10 minutes; also confirm your conditions (if any) actually match agents that have run recently |
| **OTLP connection info** does not appear on the resource's Overview page | OTLP support was not turned on when the resource was created | You cannot retrofit it — create a new Application Insights resource with **Enable OTLP support** selected, then update the sync with the new endpoint |
| You cannot add another sync | Your tenant already has 10 syncs | Delete one you no longer need, or edit an existing sync's conditions to also cover the new agents |
| Data lands in the Log Analytics workspace but not the Event Hub | Diagnostic setting category list does not actually match where OTLP data lands, or it has not been created yet | Re-run `az monitor diagnostic-settings categories list` against the resource and compare against the categories enabled on your diagnostic setting; confirm the setting exists with `az monitor diagnostic-settings list --resource <APP_INSIGHTS_RESOURCE_ID>` |
| Event Hub **Incoming Messages** climbs, but a specific downstream consumer never sees anything | The consumer's own identity lacks the Azure Event Hubs Data Receiver role on the namespace, or it is pointed at the wrong Event Hub / consumer group | Check the consumer's managed identity role assignments on the namespace directly (`az role assignment list --scope <EVENTHUB_NAMESPACE_RESOURCE_ID>`); a role assignment having been granted to the *wrong* principal is easy to miss because the diagnostic setting itself will show as healthy either way |

---

## 8. Good to know

- **This is a preview feature.** UI labels, role names (Agent365Observability / maven-prod) and endpoint formats can change — re-check Microsoft's current documentation if something in this guide stops matching what you see.
- **Cost.** Data ingestion and retention in Application Insights / Log Analytics, and any Event Hub throughput units, are billed to your Azure subscription. There is no cost on the Microsoft 365 / Agent 365 side for this feature itself.
- **Data residency.** Synced activity is stored in the Azure region of your Application Insights resource and Log Analytics workspace, independent of where your Microsoft 365 tenant's data normally resides — choose the region deliberately.
- **Privacy.** If you turn on **Include prompts and responses**, synced activity can include full prompt/response content and, where an agent reports it, user IDs and email addresses. Treat access to the destination resources accordingly.
- **All resource names, tenant IDs and subscription IDs in this guide are placeholders.** Replace every `<ANGLE_BRACKET>` with your own values; nothing here identifies a real tenant.

---

## 9. Tear it down

```powershell
# Remove the Event Hub fan-out
az monitor diagnostic-settings delete --name "<DIAGNOSTIC_SETTING_NAME>" --resource "<APP_INSIGHTS_RESOURCE_ID>"
az eventhubs eventhub delete --name <EVENTHUB_NAME> --namespace-name <EVENTHUB_NAMESPACE> -g <RESOURCE_GROUP>
# (delete the namespace too if nothing else uses it)
az eventhubs namespace delete --name <EVENTHUB_NAMESPACE> -g <RESOURCE_GROUP>

# Remove the Microsoft 365 side: in admin.cloud.microsoft > Agents > Settings >
# Agent activity sync, select the sync and choose Delete.

# Remove the Azure side (also deletes the managed DCR/DCE automatically)
az monitor app-insights component delete --app <APP_INSIGHTS_NAME> -g <RESOURCE_GROUP>
```

---

*Last verified against the Microsoft Agent 365 and Azure Monitor documentation current as of December 2026. This is a preview feature — expect change.*
