# Reference Control Plane: action broker (the containment loop, README Stage E)

The viewer reads. The broker is the write side: it sends commands back to Entra Agent ID, Agent 365, Defender and Conditional Access. It is a separate web app with its own managed identity, so the read-only viewer never holds a write role.

## What it can do

| Tier | Command | Product | Call | Who must approve |
|---|---|---|---|---|
| 0 | `incident.tag` | Defender | `PATCH /v1.0/security/incidents/{id}` (customTags) | Nobody. It runs at once. |
| 1 | `agent.disable`, `agent.enable` | Entra Agent ID | `PATCH /beta/servicePrincipals/{id}/microsoft.graph.agentIdentity` (accountEnabled) | One approver (the requester can be the approver) |
| 1 | `package.block`, `package.unblock` | Agent 365 | `POST /beta/copilot/admin/catalog/packages/{id}/block` or `/unblock` | One approver |
| 2 | `ca.quarantine_agent` | Entra Conditional Access | `POST /beta/identity/conditionalAccess/policies` (blocks one agent identity, report-only by default) | A different approver than the requester |
| 2 | `ca.release_policy` | Entra Conditional Access | `DELETE` on a policy the broker created (name starts `RCP-Quarantine-`) | A different approver |

Not built, and why: Purview DLP policy changes have no Graph management API (they are portal or Security & Compliance PowerShell), and Agent 365 per-tool governance and Defender AI agent runtime-protection settings have no API we could find. See `../FINDINGS.md`.

## Rules the broker enforces

1. **Proposal first.** Every command shows the target, its current state and the exact request before anything runs.
2. **Tiers.** Tier 0 runs at once, tier 1 needs an approver, tier 2 needs a different approver and is off unless `tier2Enabled` is true.
3. **Scope.** The target's display name must match `allowedTargetRegex`, or the broker refuses it. Keep this narrow.
4. **Reason required.** At least 5 characters, written to the audit log.
5. **Read-back.** After each change the broker reads the object again and polls for up to about 24 seconds. If the change is not seen, the proposal ends as `unverified`, not `done`.
6. **Audit.** Every propose, approve, reject, execute and refusal is appended to `$HOME/data/audit.jsonl` and shown on the page.
7. **Kill switch.** Set the app setting `BROKER_READONLY=true` and every change is refused.
8. **Sign-in.** App Service Authentication with "assignment required". The signed-in user (`X-MS-CLIENT-PRINCIPAL-NAME`) is the requester or approver. The approver list is in the config.

## Risk signals propose commands (a person still approves)

A watcher inside the broker polls Defender alerts (`GET /v1.0/security/alerts_v2`, every 30 seconds by default). When an alert matches a rule, it creates a **proposal** and stops. It never approves and never runs anything.

```json
"signals": {
  "enabled": true, "pollSeconds": 30, "lookbackMinutes": 240, "proposalMinutes": 240,
  "rules": [{ "name": "prompt-injection", "titleRegex": "prompt ?inject|SuspPrompt", "action": "agent.disable",
              "agentNameRegex": "^<agent-name>", "cooldownMinutes": 60 }]
}
```

Hard limits in the code, not in the config:
- Automatic proposals can only be `agent.disable` or `package.block` (tier 1, reversible, aimed at an agent identity or package). Never a device, a user account or a policy, so nothing can lock a machine out.
- The rule's `agentNameRegex` must match **exactly one** agent identity that is also inside `allowedTargetRegex`, or nothing is proposed.
- Defender reuses an open alert for repeat detections on the same device, so the watcher polls on `lastUpdateDateTime` and treats each new `lastActivityDateTime` as a new signal (one proposal per alert, activity time and rule). Only activity inside `lookbackMinutes` counts, so an old alert that was merely updated does not raise a proposal.
- A cooldown after any proposal for the same command, including rejected ones.
- A proposal that nobody approves expires after `proposalMinutes` and nothing happens.
- Alert titles change with the Defender signature (we saw `'PromptInjection' malware was prevented`, then `'SuspPrompt' malware was prevented`), so match the threat family, not one title. The page shows the latest alert titles the watcher saw.
- Replayed alerts do not count towards the cooldown. Audit and pending proposals are stored under `/home/data`, so they survive a restart.
- Local agents (for example Claude Code on a device) have no Entra agent identity, so a rule names the agent identity to contain. The mapping from alert to agent is a rule, not a discovered link.

**Timing.** Each proposal records the steps and shows the seconds between them: activity to alert (Defender), alert to broker, broker to proposal, waiting for a person, approve to verified, approve to the Entra audit record, and activity to verified. The Entra step is found by the broker reading `auditLogs/directoryAudits`; the viewer shows the same record from the Event Hub.

**Replay.** An approver can replay an existing alert id as a new signal (the page marks it as a replay). Use it to demonstrate the flow without waiting for a new detection.

Extra roles for this: `SecurityAlert.Read.All` and `AuditLog.Read.All` (read-only).

## Two more signal sources (Stage E drills)

Besides Defender alerts, a rule can read other sources. They follow the same limits (only `agent.disable` or `package.block`, the target in scope, a cooldown, expiry, a person approves). See [`../STAGE-E.md`](../STAGE-E.md).

| `source` | Reads | Signal | Needs |
|---|---|---|---|
| `toolcalls` | The agent's own spans in Log Analytics, every 10 s | A tool-call span whose tool is not in `allowedTools` | Log Analytics Reader on the workspace, and `logAnalytics.workspaceId` in the config |
| `gsa` | Global Secure Access traffic in Graph, every 15 s | A `block` of an MCP tool in `tools` | `NetworkAccess.Read.All` |

```json
"logAnalytics": { "workspaceId": "<workspace customer id>" },
"signals": { "rules": [
  { "name": "tool-not-approved", "source": "toolcalls", "agentId": "<agent identity id>", "allowedTools": ["tool_a", "tool_b"], "action": "agent.disable" },
  { "name": "gsa-mcp-block", "source": "gsa", "agentId": "<agent identity id>", "tools": ["export_customer_pii"], "action": "agent.disable" } ] }
```

A proposal nobody approves is marked `expired` after `proposalMinutes`; before this fix it stayed `pending` and silenced every new signal for the same command through the cooldown check.

## Roles on the managed identity

| Role | Used for |
|---|---|
| `SecurityIncident.ReadWrite.All` | Incident tags, and listing incidents |
| `AgentIdentity.ReadWrite.All` | Disable or enable an agent identity, and listing them |
| `CopilotPackages.ReadWrite.All` | Block or unblock a package, and listing packages |
| `SecurityAlert.Read.All`, `AuditLog.Read.All` | Read-only: the signal watcher and timing |
| `NetworkAccess.Read.All` | Read-only: the GSA rule |
| Log Analytics Reader (Azure role on the workspace) | Read-only: the tool-call rule |
| `Policy.ReadWrite.ConditionalAccess`, `Policy.Read.All` | Tier 2 only (deploy with `-EnableTier2`) |

In production, give tier 2 its own identity and app so a compromise of the tier 0 and 1 path cannot change policy.

## Deploy

1. Add `BrokerApp`, `BrokerUsers` and `BrokerScope` to `scripts\config.ps1` (see `config.example.ps1`).
2. Run `scripts\40-deploy-broker.ps1` (add `-EnableTier2` for Conditional Access). It creates the app on the viewer's plan, the identity, the roles, the sign-in app with assigned users, and deploys the code.
3. Open the printed address signed in as one of the broker users.

The config is the app setting `BROKER_CONFIG_JSON`:

```json
{
  "tenantId": "<tenant-id>",
  "allowedTargetRegex": "^<agent-name-prefix>",
  "approvers": ["<user1>", "<user2>"],
  "tier2Enabled": false,
  "tier2SeparateApprover": true,
  "proposalMinutes": 30,
  "miResource": "https://graph.microsoft.com/",
  "signals": { "enabled": true, "rules": [ { "name": "prompt-injection", "titleRegex": "prompt ?inject|SuspPrompt", "action": "agent.disable", "agentNameRegex": "^<agent-name>" } ] }
}
```

After you grant a new role to the identity, the platform can keep serving a cached token without it for up to a day. Change `miResource` (add or drop the trailing slash) to get a fresh token.

## Close the loop in the viewer

Every command shows up in the viewer's Entra plane a minute or two later: `Update service principal` for an agent disable, `Add conditional access policy` by the broker's identity, and so on. That is the proof that the command reached the product. Search for the broker's app name.

## Things we saw while building it (see `../FINDINGS.md`)

- Blocking an Agent 365 package disables its agent identity in Entra, and unblocking enables it again. Disabling the identity marks the package blocked. The changes show as `Update service principal` by "Microsoft 365 App Catalog Services". Treat them as one command.
- Reads lag writes by several seconds, which is why the broker polls.
- An incident that Defender has merged into another (status `redirected`) did not accept a tag. An active incident did.

## Safety

- Use a lab or test tenant. Do not point `allowedTargetRegex` at anything you cannot afford to disable.
- Conditional Access is created in report-only mode by default. Check the Conditional Access Insights and Reporting workbook before you use `enforce`.
