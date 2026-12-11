# Agent 365 data planes: reference

Status: Reference, verified against a test tenant in November 2026, with Plane 2 (Agent 365 observability) re-verified and confirmed in December 2026 — see [`plane-2-observability-build/README.md`](plane-2-observability-build/README.md). Items marked Follow-up still need confirmation from Microsoft before you treat them as commitments. Several features involved are in Preview, so names, tables and behavior can change. The diagram is in [`data-planes-diagram.svg`](data-planes-diagram.svg) (editable source: [`data-planes-diagram.excalidraw`](data-planes-diagram.excalidraw), open it at https://excalidraw.com).

## Purpose

This document describes the five data planes that carry information about Agent 365 agents, explains why each one is a separate plane, and recommends how to extract, store, and correlate each plane in a control plane you own.

## What Makes Something a Plane

A data source is treated as a separate plane when it meets these tests:

1. **Different system of record:** Microsoft owns and produces the data in a separate service.
2. **Different question:** It answers a question the others cannot answer.
3. **Different export interface:** It has its own supported way to extract the data.
4. **Different retention and authority:** It has its own retention rules and is the authoritative source for specific questions.

Each plane below meets these tests. Combining any two would lose either the native export path, the authoritative source, or both.

## Summary

| # | Plane | Question it answers | Export path | Destination in your control plane |
|---|---|---|---|---|
| 1 | Microsoft Entra Agent ID | Which agent identity acted, was access allowed, and was it risky? | Entra diagnostic settings → Event Hub entra-agent-identity (and/or Log Analytics) | Identity records |
| 2 | Agent 365 observability (OTel) | What did the agent do while executing? | App Insights / Log Analytics → data export → Event Hub agent365-otel-execution | Execution records |
| 3 | Microsoft Defender XDR | Was the behavior suspicious or malicious, did runtime protection act, and which incident is it part of? | Defender XDR Streaming API → Event Hub defender-agent-security | Security records |
| 4 | Microsoft Purview | What regulated data was involved, which policy applied, and what audit record must be kept? | Office 365 Management Activity API (primary); Graph audit query (reconciliation) | Compliance records |
| 5 | Agent 365 registry | What agent is this, who owns it, and what can it access? | Microsoft Graph API | Inventory records |

## Why Each Is a Plane

### Plane 1: Microsoft Entra Agent ID

**Why it is a plane**
- **System of record:** Entra is the identity provider. It issues the tokens and records sign-ins, identity lifecycle changes, and Conditional Access decisions for agent identities.
- **Question:** Entra is the only source that answers identity and access questions: who signed in, who created or changed an agent identity, and whether access was allowed or blocked.
- **Export:** Entra uses diagnostic settings, which are separate from Agent 365 and Application Insights.
- **Authority:** Entra is authoritative for identity and access. Agent 365 observability does not record authentication or Conditional Access outcomes, so it cannot replace Entra.

**What it contains**
- Agent sign-in records, including the `agentSignIn` event type
- Audit events for agent identity blueprints, agent identities, and agent user accounts (`agentType` and `blueprintId` fields)
- Conditional Access results for agent identities and agent user accounts
- ID Protection risk detections and risk levels for agents

**Why diagnostic settings are required**
- Entra keeps audit and sign-in logs for 7 days on the Free tier and 30 days on P1 and P2. Records older than that are not available.
- Diagnostic settings are the supported way to push these logs continuously to Event Hubs you own, Log Analytics, or storage, so you keep your own copy.
- Graph sign-in and audit APIs can read the logs, but only within the retention window. Use them for backfill and reconciliation, not as the primary streaming source.
- Follow-up: Confirm your Entra license tier, since it sets the retention window, and confirm the export limits for agent sign-ins.

Reference: https://learn.microsoft.com/en-us/entra/identity/monitoring-health/reference-reports-data-retention
Reference: https://learn.microsoft.com/en-us/entra/agent-id/sign-in-audit-logs-agents

### Plane 2: Agent 365 Observability (OpenTelemetry)

**Update, December 2026 — the customer-owned Application Insights path is now confirmed.** It ships as **Agent activity sync** (preview) in the Microsoft 365 admin center (Agents > Settings > Agent activity sync), documented at [learn.microsoft.com/microsoft-agent-365/admin/sync-agent-activity-azure-monitor](https://learn.microsoft.com/microsoft-agent-365/admin/sync-agent-activity-azure-monitor). This resolves the open product question below: Agent 365 writes to an Application Insights resource you own, not only to the Microsoft-hosted Observability API the CLI consents to. A full, verified build guide (including the exact reserved endpoint shape and the role assignment Agent 365 needs) is in [`plane-2-observability-build/README.md`](plane-2-observability-build/README.md), which also adds an Event Hub fan-out step beyond what the admin-center feature does on its own.

**Why it is a plane**
- **System of record:** Agent 365 runtime instrumentation records each agent run as a tree of OpenTelemetry spans.
- **Question:** It is the only source that shows execution: the agent invocation, the inference call to the model, and the tool calls, with their timing and errors.
- **Export:** Data is written to a customer-owned Application Insights resource via Agent activity sync (native OTLP ingestion), then re-exported with an ordinary Azure Monitor diagnostic setting if you want an Event Hub fan-out.
- **Authority:** It is authoritative for what the agent did and how it ran. It is not authoritative for identity, security decisions, or compliance records.

**What it contains**
- Agent invocation (the top-level run, including the user request)
- Inference call (the request sent to the model)
- Tool invocation (the tool call and the request passed to it)
- Errors, execution context, and conversation or user identifiers where reported

**Recommended export**
- Agent activity sync (Microsoft 365 admin center) → Application Insights (customer subscription, OTLP support on) → diagnostic setting → Event Hub agent365-otel-execution → your consumers. See [`plane-2-observability-build/README.md`](plane-2-observability-build/README.md) for the exact steps, including the Monitoring Metrics Publisher role assignment Agent 365 needs on the auto-created data collection rule, without which the sync looks configured but delivers nothing.
- KQL query API (`OTelSpans`, `OTelEvents`, `OTelResources` tables) for backfill and reconciliation
- Purview audit feed (`Workload = Agent365`) remains a second, independent path for the same execution data — keep both until your correlation rules are proven, same as the guidance below.

Follow-ups (narrowed now that the export path itself is confirmed):
- The full GenAI attribute schema across `OTelSpans` / `OTelEvents` / `OTelResources`
- Whether Private Link (AMPLS) applies to the Agent activity sync write path
- Whether "Include prompts and responses" in the sync's setup, versus the Purview feed's own content controls, need to be governed consistently
- Licensing: Agent activity sync for third-party agents needs an Agent 365 or Microsoft 365 E7 seat assigned somewhere in the tenant; confirm this does not surprise an eval tenant that only has first-party agents today

### Plane 3: Microsoft Defender XDR

**Why it is a plane**
- **System of record:** Defender is Microsoft's security detection and response service. It produces alerts, behaviors, and incidents.
- **Question:** It answers whether the activity was malicious or suspicious, whether runtime protection acted, and which incident the activity belongs to. OTel records describe what happened, not whether it was a threat.
- **Export:** Defender XDR has its own Streaming API to Event Hubs or storage.
- **Authority:** Defender is authoritative for security detections and incident response. It uses Agent 365 observability as an input, so the two overlap on purpose, but Defender adds its own findings on top.

**What it contains**
- Streaming API: Advanced Hunting events. Each record includes the event name, the time Defender received it, the tenant identifier, and the event JSON in `properties`.
- `AlertInfo` and `AlertEvidence`: alerts and related entities, including AI agent detections (`AlertEvidence` includes an AI agent entity for local agents). The prompt text of a prompt-injection alert was not in the stream. It was in the alert `description` returned by the Graph security API.
- `BehaviorInfo` and `BehaviorEntities`: runtime protection audit and block behaviors
- `CloudAppEvents`: Agent 365 activity when the Microsoft 365 connector is enabled in Defender for Cloud Apps
- `AgentsInfo`: agent inventory and configuration as seen by Defender

**Recommended export**
- Defender XDR Streaming API → Event Hub defender-agent-security → your security consumers

Follow-ups:
- Which Streaming API tables contain the Agent 365 fields, and whether `CloudAppEvents`, `AgentsInfo`, `BehaviorInfo`, and `BehaviorEntities` are streamable or hunting-only
- The exact `BehaviorInfo` fields and ActionType values for runtime protection audit and block events
- Whether cloud-agent alerts use the same title or identity as local-agent prompt injection alerts
- Defender coverage for Copilot Studio runtime protection and third-party agents

### Plane 4: Microsoft Purview

**Why it is a plane**
- **System of record:** Purview is Microsoft's compliance and data governance service. Its unified audit log is the governed record of activity.
- **Question:** It answers what regulated or sensitive data was involved, which policy applied, and what defensible record must be retained for eDiscovery, retention, and Communication Compliance.
- **Export:** Purview has its own supported interfaces: the Office 365 Management Activity API and the Graph audit query. Purview data does not flow through Application Insights.
- **Authority:** Purview is authoritative for compliance and data-security evidence. OTel traces are operational and do not replace the audit record.

**What it contains**
- AI interaction audit records: prompts and responses for supported AI apps, Microsoft 365 service, referenced files and sites, and sensitivity labels
- DLP and sensitive information detection results
- Communication Compliance and eDiscovery workflows (kept in Purview)
- Retention records

**Recommended export**
- Management Activity API (primary, continuous) → your compliance consumers
- Graph audit query for historical search and reconciliation
- Portal exports for ad hoc review only. Portal exports are capped (50,000 records per search for Audit Standard, 1,000,000 for Audit Premium).

Follow-ups:
- Management Activity API content types for Agent 365 and AI interaction events, and DLP event coverage
- Whether Copilot-style and Agent 365-style audit records overlap for the same interaction, and which fields are authoritative
- Supported ingress APIs for your custom agents, and licensing

### Plane 5: Agent 365 Registry

**Why it is a plane**
- **System of record:** The Agent 365 registry is the inventory of agents, their metadata, owners, and aggregated usage metrics.
- **Question:** It answers what agents exist, who owns them, and how they are used. Runtime, security, and compliance planes do not provide a complete inventory.
- **Export:** Microsoft Graph is the supported interface, and it is available now.
- **Authority:** The registry is authoritative for inventory and ownership. It is not runtime telemetry.

**What it contains**
- Agent inventory and metadata
- Ownership and platform information
- Aggregated metrics such as session and user counts

**Recommended export**
- Microsoft Graph → your inventory service → control plane

Follow-ups:
- Exact Graph endpoints, permission scopes, paging, and throttling limits

## Architecture

```
Entra Agent ID ──► diagnostic settings ──► Event Hub entra-agent-identity ──┐
                                                          │
Agent 365 OTel ──► App Insights (Agent activity sync, OTLP) → diagnostic setting ──► Event Hub agent365-otel-execution ──┤
                                                          │
Defender XDR ──► Streaming API ──► Event Hub defender-agent-security ──────────┤
                                                          ├──► your correlation layer ──► your control plane
Purview ──► Management Activity API ─────────────────────┤
                                                          │
Agent 365 registry ──► Microsoft Graph ──────────────────┘

Reconciliation: KQL query API (App Insights), Graph audit query (Purview)
```

## Correlation

Each plane keeps its own records. Your correlation layer joins them using these keys:
- Agent identity (`agentType`, `blueprintId`, and service principal or app identifiers)
- User identifier
- Conversation or invocation identifier
- Resource or tool identifier
- Timestamp

Example join chains to validate:
- Entra sign-in → Agent 365 invocation → tool call → Defender alert → Purview audit record
- Entra audit event → agent identity lifecycle → registry record

Do not deduplicate early. Keep overlapping records until your rules are proven.

## Authority by Question

| Question | Authoritative plane |
|---|---|
| Which agent identity signed in, and was it allowed? | 1. Entra |
| Who created, changed, or deleted an agent identity? | 1. Entra |
| Was the agent identity risky, and did Conditional Access block it? | 1. Entra |
| What did the agent do during this run? | 2. Agent 365 OTel |
| Was the behavior malicious or suspicious? Did runtime protection act? Which incident? | 3. Defender |
| What regulated or sensitive data was involved, and which policy applied? | 4. Purview |
| What defensible audit record must be retained? | 4. Purview |
| Which agents exist, who owns them, and what can they access? | 5. Registry |

## Content Minimization

- Decide whether OTel traces include prompt and response content. Defender evidence can include redacted snippets, but they may still be sensitive.
- Do not duplicate regulated content across planes unless there is a defined use case.
- Prefer identifiers, labels, risk levels, and detection metadata over raw content in your control plane.
- Apply redaction before data leaves Azure, and log access to all telemetry.

## Follow-ups Summary

**Entra:** coverage matrix for agent identities (sign-ins, lifecycle audit, Conditional Access, ID Protection); license tier; export limits for agent sign-ins.

**Agent 365 OTel:** confirmed export path (Agent activity sync, December 2026 — see [`plane-2-observability-build/README.md`](plane-2-observability-build/README.md)); still open: full GenAI attribute schema; Private Link (AMPLS) support; content controls consistency between the Application Insights and Purview paths.

**Defender:** Streaming API table coverage; `BehaviorInfo` values; cloud-agent alert identity; Copilot Studio and third-party coverage.

**Purview:** Management Activity API content types; DLP coverage; duplicate audit records; ingress API licensing.

**Registry:** Graph endpoints, scopes, paging, and throttling.

**Cross-plane:** correlation identifiers across all five planes; cost model for Event Hub throughput and Application Insights ingestion; licensing for Entra Agent ID, Defender AI agent protection, DSPM for AI, and Agent 365.

## Next Steps

1. Confirm the Entra coverage matrix and the cross-plane correlation identifiers first. They are the basis for the transaction graph.
2. Set up Entra diagnostic settings to a test Event Hub (the Reference Control Plane scripts, in the separate private [`Agent-365-Eval`](https://github.com/stscholz914/Agent-365-Eval/blob/main/reference-control-plane/README.md) repo, do this) and confirm agent sign-ins and audit events arrive.
3. Confirm the Defender and OTel items that decide whether those planes are production-ready.
4. Build a proof of concept that joins one agent transaction across all five planes.
5. Agree on correlation keys and authority rules with your identity, security, compliance, and data teams.

## What a real tenant showed (November 2026)

These notes come from building the Reference Control Plane against a test tenant. It lives in a separate, private repo: [`Agent-365-Eval`](https://github.com/stscholz914/Agent-365-Eval/blob/main/reference-control-plane/README.md). Details and evidence are in its [`FINDINGS.md`](https://github.com/stscholz914/Agent-365-Eval/blob/main/reference-control-plane/FINDINGS.md).

| Plane | Observed |
|---|---|
| 1 Entra | Delivered to Event Hubs within minutes. Agent audit events carry `agentType`. Agent sign-ins ride inside the existing sign-in categories (there is no separate agent sign-in category). `RiskyAgents` and `AgentRiskEvents` are new log categories you can switch on. |
| 2 Observability | **Confirmed, December 2026: both paths are live.** Agent activity sync (Microsoft 365 admin center) streams agent runs to a customer-owned, OTLP-enabled Application Insights resource — verified end to end, including an Event Hub fan-out, in [`plane-2-observability-build/README.md`](plane-2-observability-build/README.md). Execution spans (`Workload = Agent365`: `InferenceCall`, `ExecuteToolBySDK`, `AISpanOutput`) also continue to arrive through the Purview audit feed, independently. Keep both until your correlation rules are proven. |
| 3 Defender | The Streaming API delivered to Event Hubs within minutes. A blocked prompt-injection test arrived as a `DeviceEvents` record with `ActionType = AntivirusDetection`. Device tables are very noisy: pick the tables you need. |
| 4 Purview | The Management Activity API returns tenant-wide records, so filter to the agents you care about. First content can take up to 12 hours after a subscription starts. |
| 5 Registry | Agent identities and the Copilot package catalog read fine with application roles. `agentRegistry/agentInstances` returned HTTP 502 in the test tenant, including with the right role. Microsoft documents that these Graph Agent Registry APIs are replaced by the Agent 365 registry, which is read through the Copilot package catalog (`/beta/copilot/admin/catalog/packages`); use that for the agent inventory. |

**Candidate correlation key.** `AgentId` in the Purview `Agent365` records equals the Entra agent identity object ID, and `AgentBlueprintId` equals the blueprint ID. `TraceId`, `OpId` and `ParentId` give the span tree. This is evidence, not confirmation, and it is still to be tested with an agent you run yourself.
