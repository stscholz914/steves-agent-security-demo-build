# Stage D: a seeded estate, an approved-agent list, and one transaction followed across five planes

Stage C proved that one agent leaves records in all five planes. Stage D asks the harder questions a customer asks next:

1. **Can I follow one transaction across the planes, and how strong is each link?** (scenario S1, 20 scripted transactions)
2. **Can I tell which agents exist that nobody approved, and which approved agents are wrong or missing?** (scenario S2)

```
approved-agent list (CSV) -----------------------------+
                                                       v
registry, Defender inventory, activity, local evidence --> estate --> reconciliation --> findings
                                                                                         (shadow, mismatches, missing)
scripted transactions (manifest) ---+
spans + Purview audit + Entra sign-ins + inventory snapshots --> correlation --> transaction view (match strength per plane)
```

## What gets built

| Piece | Where | Notes |
|---|---|---|
| Estate | [`ui/estate.py`](ui/estate.py), `GET /api/estate` | One row per agent the planes know about: registry identity and package, Defender inventory, activity, and local agents seen in alert evidence. Read-only, from the canonical store |
| Reconciliation | [`ui/reconcile.py`](ui/reconcile.py), `GET /api/reconcile`, **Reconciliation** button | Approved list against the estate. Twelve finding kinds, listed in [`estate/README.md`](estate/README.md) |
| Approved-agent list and answer key | [`estate/`](estate/README.md) | A list builder that plants known mistakes, and a self-test that runs with no tenant |
| Correlation service | [`ui/correlate.py`](ui/correlate.py), `GET /api/transactions`, `GET /api/transaction`, **Transactions** button | For each transaction: which stored records belong to it and HOW they were matched. Nothing is merged or de-duplicated |
| Scripted transactions | [`sdk-agent/run-transactions.py`](sdk-agent/run-transactions.py), [`sdk-agent/agent.py`](sdk-agent/agent.py) | 20 transactions, each its own process, sign-in, session ID and token correlation ID. A mix of tools and turn counts, and two that end in a tool error. Writes a manifest (the ground truth) |
| Loader | [`infra/load-seed.py`](infra/load-seed.py) | Loads a list or a manifest as the database administrator. The web app's role can only read these tables |
| Owners and sponsors | [`adapters/registry/`](adapters/registry/) | The registry poller now also reads each agent identity's owners and sponsors (two small Graph calls per identity) |

## Run it

```powershell
cd scripts
.\50-deploy-core.ps1            # adds the new tables, the owner/sponsor read and the new endpoints; safe to run again

# 1. Script the transactions (same environment variables as Stage C)
cd ..\sdk-agent
$env:RCP_ACT_AS_USER_ID = '<object ID of the user the agent acts for>'     # optional: gives the spans a delegating user
python run-transactions.py --run-id rcp-run-001 --count 20 --gap 20 --manifest manifest-rcp-run-001.jsonl

# 2. Register them as the ground truth (needs a temporary database firewall rule for your IP)
cd ..
python infra\load-seed.py --host <db host> --admin <your upn> --manifest sdk-agent\manifest-rcp-run-001.jsonl `
    --run-id rcp-run-001 --description "20 scripted S1 transactions" --scenarios sdk-agent\manifest-rcp-run-001-scenarios.json

# 3. Build and load an approved list with known mistakes (see estate\README.md)
python estate\make_approved_list.py --host <db host> --user <your upn> --protect "^<test agent name>" --out approved.csv --plan plan.json
python infra\load-seed.py --host <db host> --admin <your upn> --approved approved.csv --name "Eval list v1"
```

Wait about 10 minutes (Entra and Purview are the slowest), then open the UI and use **Transactions** and **Reconciliation**. `RCP_JOIN_TARGET` (default 0.95) is the share of transactions that must join in each plane for the gate.

## How a transaction is followed

A transaction is one agent session: the session ID the agent stamps on every span. For each one the service finds records in each plane and states the strength of the link.

| Plane | How it is joined | Strength |
|---|---|---|
| 2 Execution (spans) | Session ID and trace ID on every span | **exact** |
| 4 Purview (`Agent365` audit) | `SessionIdentity` and `TraceId` equal the span's session and trace. Each turn writes an invoke and a tool record, so the service also checks that the expected number has arrived | **exact** (or **partial** while records are still arriving) |
| 1 Entra (sign-in) | The agent sends a correlation ID as `client-request-id` on its token request. Entra records it as the sign-in's `correlationId`, and the agent stamps the same value on its spans (`rcp.token.correlation_id`) | **exact** |
| 1 Entra, when the agent does not do that | Same agent identity, the sign-in that opened the token the agent used (before the first span, within about 95 minutes) | **agent+time** |
| 3 Defender, 5 Registry | Same agent identity. These are state snapshots with no activity time, so the snapshot in force at the end of the transaction is shown | **agent** (not per transaction) |

Say this plainly when you show it: **planes 3 and 5 describe the agent, not the transaction.** They join on the agent identity. Planes 1, 2 and 4 join on the transaction itself.

## Gate result

Run `rcp-run-002`: 20 scripted transactions as one registered agent identity.

| Plane | Joined | Exact | How |
|---|---|---|---|
| 1 Entra | 20 of 20 | 20 | `correlationId` equals the `client-request-id` the agent sent |
| 2 Execution | 20 of 20 | 20 | Session and trace ID |
| 3 Defender | 20 of 20 | 0 | Agent identity (inventory snapshot) |
| 4 Purview | 20 of 20 | 20 | Session and trace ID; every transaction had all its expected records (invoke and tool, per turn) |
| 5 Registry | 20 of 20 | 0 | Agent identity (snapshot) |

All 20 joined in all five planes. The two transactions scripted to fail show the same outcome in two planes: a failed tool span in plane 2 and a Purview `error` result in plane 4.

Delays, event to stored in the control plane (median, worst case): execution 14 s and 23 s, Purview 164 s and 321 s, Entra 220 s and 416 s. The Entra sign-in was logged 50 to 105 ms before the transaction's first span.

**S2:** the list loaded for the test has 14 planted mistakes (3 shadow agents, 2 owner mismatches, and one each of sponsor, blueprint, id, name and platform mismatch, revoked-but-active, pending-but-active, and 2 approved agents that do not exist). The reconciliation reported all 14 and nothing else. See [`FINDINGS.md`](FINDINGS.md) for what was learned, including the run that did not pass.

## Live shadow-agent test (S2, arrival time)

[`estate/live-shadow-test.py`](estate/live-shadow-test.py) creates a new agent identity from your blueprint (the blueprint's credential carries the role `AgentIdentity.CreateAsManager`), optionally makes it sign in, and times when each plane and the reconciliation first show it. Run it twice in the test tenant (the first with the steps done by hand, the second with the script):

| Step | Run 1 (seconds from creation) | Run 2 (script) |
|---|---|---|
| Entra audit record stored (`Add service principal`) | 142 | 156 |
| Registry (`agentIdentity`) stored | 205 | 202 |
| Reconciliation reports a **shadow** finding (medium: enabled, no activity) | about 210 | 207 |
| The new agent signs in; Entra sign-in stored | 285 after the sign-in | 220 after the sign-in |
| The finding becomes **high** (active in the last 7 days) | next read after the sign-in was stored | 229 s after the sign-in |
| Defender inventory (`AgentsInfo`) | not seen in 14 minutes | not seen in 4 minutes (deleted then) |

A shadow agent was reported about 3.5 minutes after it was created, and the finding escalated about 4 minutes after it first signed in. The registry poller reads every 10 minutes, so this was a lucky phase; the worst case is the poll interval plus the Entra audit delay.

After the test the agents were deleted. A registry snapshot says nothing about deletion, so the estate now reads Entra's `Remove service principal` audit records (matched on the object ID) and shows the agent as **deleted**: it is no longer a shadow agent, and an approved agent that was removed is reported as `approved-deleted`.

## Limits

- **A first run lost transactions before any plane saw them.** The Agent 365 SDK's default trace sampler keeps about 5 traces a second and drops the rest without saying so. In the first 20-transaction run (`rcp-run-001`), 3 transactions had no span and no Purview record at all, and others lost a turn. Short test runs of single-turn transactions lost between 1 in 8 and 6 in 10. The records were already missing in Application Insights, so the loss was in the agent, not in the control plane. `agent.py` now sets `OTEL_TRACES_SAMPLER=parentbased_always_on` (10 of 10 single-turn runs delivered, then 20 of 20 in `rcp-run-002`). Set `RCP_KEEP_SDK_SAMPLER=1` to see the default behaviour. Decide the sampling policy with the owner of the evidence before you rely on this telemetry for audit.
- **Planes 3 and 5 are agent-level.** They cannot say which transaction a snapshot belongs to. A Defender alert would be a per-event record, but a benign transaction raises none.
- **The Entra exact match needs an agent that sends its own correlation ID.** The exact match is not available for agents you do not control. For them the sign-in is matched by agent and time, which can be ambiguous if two transactions of one agent start within the same token lifetime (the service reports how many alternatives there were).
- **Purview delay varies a lot.** This run's records arrived in minutes, against a tenant-wide median of about 2.8 hours measured earlier. A transaction whose records have not arrived shows **partial** or **none**, then joins on a later read. Do not read a single run as a promise.
- **The estate is only as complete as the planes.** An agent no plane has seen, and local agents that raised no Defender alert, are not in it. The new test agents did not appear in Defender's inventory in the 14 minutes the first one was watched (the second was deleted after 4). The inventory may list only agents from supported platforms, or take longer; this was not established, so for this kind of agent the registry and Entra are the planes that notice it, and plane 3 does not.
- **Snapshot state.** See the limits in [`estate/README.md`](estate/README.md).
- **Scripted transactions use one agent and one user.** Twenty transactions from one agent show the join, not the mix of a real estate.
