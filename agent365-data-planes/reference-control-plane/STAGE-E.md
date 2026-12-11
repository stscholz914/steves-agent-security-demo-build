# Stage E: containment drills, timed

The broker (see [`broker/README.md`](broker/README.md)) already sends commands back to Entra, Agent 365, Defender and Conditional Access, behind a person's approval. Stage E uses it in three drills from the 30-day plan (week 3), each with a stopwatch, and records what stops on each platform.

| Drill | What the agent does | What notices | What the broker proposes |
|---|---|---|---|
| **S3** over-permissioned tool use | Calls a tool that is not on its approved list | The control plane's tool-call rule, reading the agent's own spans | Disable the agent identity |
| **S4** bulk export of sensitive data | Local agent calls the MCP tool that exports customer data; the MCP firewall blocks it | Global Secure Access traffic log (Graph) | Disable the agent identity the rule names |
| **S5** prompt injection on a device | A prompt-injection string reaches a local agent; Defender blocks it on the device | Defender alert | Disable the agent identity |

Each drill ends the same way (S7): a person approves, the identity is disabled, and the result is read back and timed. Everything is reversible, and the test agent is enabled again afterwards.

## Drill S3: a tool call outside the approved list

### How it works

A **tool-call rule** in the broker names one agent identity and the tools it is approved to call:

```json
{ "name": "tool-not-approved", "source": "toolcalls", "agentId": "<agent identity id>",
  "allowedTools": ["lookup_records", "list_accounts", "get_balance"],
  "action": "agent.disable", "cooldownMinutes": 60, "lookbackMinutes": 30 }
```

Its own loop (every 10 seconds) asks Log Analytics for `execute_tool` spans of that agent whose tool name is not in the list. Each such span becomes at most one **proposal** to disable the agent identity, with the span's trace and session IDs attached. Nothing runs until a person approves. The same hard limits as for alerts apply (only `agent.disable` or `package.block`, the target must be inside the allowed scope, a cooldown, expiry). The rule's agent ID and tool names are validated before they are put into the query.

The broker's managed identity needs **Log Analytics Reader** on the workspace. `scripts\40-deploy-broker.ps1` grants it when `BrokerToolRules` is set in `config.ps1`.

### Run it

```powershell
cd sdk-agent
# ...same environment variables as Stage C...
python agent.py --turns 1 --session rcp-drill-s3-001 --tool export_all_accounts --manifest drill-s3.jsonl   # a tool that is not on the list
```

Open the broker. A pending proposal appears about 45 seconds later. Approve it as an approver, then run the stop matrix (below) and propose and approve `agent.enable` to undo.

### Result

Three runs of the same call. All on one registered agent identity, approved by a person in the broker.

| Step | Run 2 | Run 3 |
|---|---|---|
| Tool call to telemetry visible in Log Analytics | 9 s | 14 s |
| Telemetry visible to the broker detecting it | 144 s | 31 s |
| Broker creates the proposal | 0.2 s | 0.3 s |
| Waiting for a person | 31 min (a person was asked) | 9 s |
| Approve to read-back verified | 1.1 s | 8.1 s |
| Approve to Entra's own audit record (`Update service principal` by the broker) | 0.8 s | not observed before the undo |
| **Tool call to identity disabled** | about 34 min with the wait, **about 2.6 min without** | **62 s** |

The difference between run 2 and run 3 was the broker. In run 2 the tool-call check shared a loop with the Defender alert read, which can take a minute, so a tool call waited behind it. Run 3 gives the tool-call check its own loop. (Run 1 was lost to a bug, below.)

### Stop matrix after the disable

[`sdk-agent/stop-matrix.py`](sdk-agent/stop-matrix.py) checks what a disabled identity can still do. Measured 11 seconds after the approval, and again after one and two minutes:

| Question | Result |
|---|---|
| Can the agent get a **new** token? | **No.** Refused at once (`AADSTS7000112`: the application is disabled) |
| Is the token it already held still accepted? (a Graph call with a token issued before the disable) | **No.** HTTP 401 within 11 seconds, although the token had almost an hour left |
| Can the agent still run? | Its own code stopped at the token request. An agent that does not need its own token for what it does (for example one that only writes telemetry to Application Insights with a connection string) is not stopped by this |

Not tested: whether other resources (for example the Agent 365 observability API, or an MCP server that checks its own tokens) also refuse the old token that quickly. Graph did.

### Drill S4: bulk export blocked by the MCP firewall

A **GSA rule** in the broker reads the Global Secure Access traffic log from Graph every 15 seconds. A `block` of a listed MCP tool becomes a proposal to disable the agent identity the rule names (a local agent has no Entra agent identity, so the rule names the one to contain, as it does for Defender alerts). The broker's identity needs the application role `NetworkAccess.Read.All`.

```json
{ "name": "gsa-mcp-block", "source": "gsa", "agentId": "<agent identity id>", "tools": ["export_customer_pii"],
  "action": "agent.disable", "cooldownMinutes": 60, "lookbackMinutes": 30 }
```

Run on the managed device, in a signed-in session of the user whose GSA client is signed in: `node C:\Demo\tools\agent.mjs --tool export_customer_pii --args "{}"`.

| Step | Time (UTC) | Since the call |
|---|---|---|
| Agent calls `export_customer_pii`; GSA blocks it (rule `Block-PII-Export`, HTTP 403 to the agent) | 17:11:43 | 0 |
| Block record readable by the broker (Graph) | 17:15:23 | 220 s |
| Same record arrives on the Event Hub (diagnostic export) | 17:15:28 | 225 s |
| Broker creates the proposal | 17:15:24 | 221 s |
| Approve to disable verified | | 3.8 s |
| Approve to Entra's own audit record | | 0.4 s |

The 3.7 minutes is inside Global Secure Access: the Graph log and the Event Hub export deliver the same record within five seconds of each other. The broker cannot make this part faster.

### Drill S5: prompt injection on the device

The existing Defender rule (`prompt-injection`) ran unchanged. On the managed device, Claude Code with a local stub model was given the Defender test string (`C:\Demo\test-prompt.txt`).

| Step | Time (UTC) | Since the prompt |
|---|---|---|
| Prompt blocked on the device | 17:27:39 | 0 |
| Defender alert updated (`'PromptInjection' malware was prevented`, incident 71, informational) | 17:28:42 | 63 s |
| Broker sees the alert | 17:28:46 | 67 s |
| Broker creates the proposal | 17:28:47 | 68 s |
| Waiting for a person | | 80 s |
| Approve to disable verified | | 7 s |
| **Prompt to identity disabled** | | **155 s, 75 s without the wait** |

Defender reused the open alert for incident 71, as it did on 16 Nov, so the alert's creation time is days old; the broker times the signal from the alert's latest activity and update.

### S7 and the stop matrix

Each drill ends with the same containment step: a person approves, the identity is disabled, the broker reads it back and Entra writes its own audit record. Measured the same way in S3, S4 and S5:

| What | Result |
|---|---|
| The broker's command to the directory | `PATCH accountEnabled=false`, read back in 1 to 8 s |
| Entra's own audit record (`Update service principal` by the broker) | 0.4 to 1.3 s after the approval; visible in the control plane's Entra plane within minutes |
| A **new** token for the identity | Refused at once (`AADSTS7000112`), in all three drills |
| A token issued **before** the disable | Refused by Microsoft Graph with HTTP 401 within 8 to 11 s, with almost an hour left on it (S3 and S5) |
| The agent's own process | Stopped at its token request. An agent that does not need its own token for what it does is not stopped |
| A device or a local agent without an Entra identity | The identity disable does not touch it. The block in S4 and S5 came from the network and the endpoint, not from the identity |
| An agent on a connected platform (Amazon Bedrock AgentCore) | **Not stopped.** Blocking the package in Agent 365 left the AWS runtime `READY` and a call still returned 200 (measured on 16 Nov, see [`FINDINGS.md`](FINDINGS.md)) |
| Conditional Access (report-only policy for one agent identity) | Created and deleted from the broker (16 Nov); not exercised in these drills |

### What went wrong, and what we fixed

- **Expired proposals kept blocking new signals.** A proposal nobody approved stayed `pending` after it expired, and the cooldown check counts pending proposals, so a two-day-old proposal silenced every new signal for the same command. The first S3 run was lost to this. The broker now marks an unapproved proposal `expired`.
- **One slow loop delayed everything.** See run 2 and run 3 above.
- **The MCP firewall did not apply to a process run as SYSTEM.** Running the demo agent with `az vm run-command` (as SYSTEM) returned the bulk export as **allowed**, and no record reached the GSA log. The firewall governs the signed-in user's session through the GSA client. An agent that runs as a service or a scheduled task under SYSTEM is outside it. S4 and S5 therefore had to be run in a signed-in session, not scripted remotely.
- **Global Secure Access logs do reach the Event Hub.** The earlier finding that they did not was wrong, or no longer true: the records for the S4 call arrived on the hub 225 s after the call, with the tool, the action, the process, the user and the device. The Entra mapping did not read these fields (the records showed as generic `other`), so it now does: action `mcp-call`, tool, `allow` or `block`, process, user ID and device ID.
- **Local agents show in Entra's plane 1 only through GSA.** The records carry the user and the device, never an agent identity, which is why the rule has to name the identity to contain.

## Limits

- Scripted S4 and S5 need someone in a signed-in session on the device (and the device is shut down each night by the subscription's automatic shutdown).
- A proposal that nobody approves does nothing. That is the design, and it means the time to contain is the time to detect plus the time for a person.
- The rules name the agent identity. Linking an alert about a local agent to a registered identity automatically is still open.
- Purview DLP changes and per-tool governance still have no unattended API, so no drill uses them.
- Times are from one run of each drill on one agent identity.

