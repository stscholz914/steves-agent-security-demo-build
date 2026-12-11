# Build it with Scout: copy-paste prompts

These prompts let an AI agent such as **Microsoft Scout** (or any agent that can run commands and drive a browser) do the work in [`README.md`](README.md) for you. You stay in charge of what only a human should do: **signing in, approving MFA or passkey prompts, doing the Defender portal step, and confirming anything that costs money, grants a permission or deletes something.**

> **Safety rules that apply to every prompt below**
> - Use a **dev/test tenant and subscription**, never production.
> - **Never paste client secrets, keys or passwords into the chat.** Sign in through the browser when Scout asks.
> - Scout must **ask before it creates anything billable, grants a role or permission, or deletes anything**. The prompts tell it to.
> - Scout must **not read, edit or delete resources it did not create** (shared workspaces, shared Event Hubs, existing diagnostic settings). It only touches its own resource group and its own diagnostic setting.
> - Ask Scout to **show real command output as evidence** for each stage, not a summary.
> - Replace every `<PLACEHOLDER>` before you send a prompt.

---

## 1. Context block (paste this first)

Paste this once at the start of a new Scout chat. It sets the ground rules so the stage prompts can stay short.

```text
I am building the Reference Control Plane from this guide: reference-control-plane\README.md in the
Agent 365 Eval repository (clone or download it into the current folder first).

Context:
- Tenant ID: <TENANT_ID> (a dev/test tenant). Subscription: <SUBSCRIPTION_NAME_OR_ID>.
- Region for resources: <AZURE_REGION>. Use a unique suffix <UNIQUE> in names.
- Users who may open the viewer: <USER_UPN_1>, <USER_UPN_2>.
- My test agent name prefix: <AGENT_PREFIX>.

Ground rules for the whole session:
1. Work one stage at a time, in the guide's order. Say which Part of the guide you are on.
2. After each stage, show me the actual command output or a screenshot as evidence. If you cannot prove it, say so.
3. Stop and ask before anything that costs money, grants a role or permission, changes a tenant-wide setting, or deletes.
4. Only create resources in the resource group named in config.ps1, plus the Entra diagnostic setting
   rcp-eval-entra-agent-identity and the app registrations the scripts create. Do not read, edit or delete
   anything else in the tenant, including existing diagnostic settings, shared workspaces or sample agents.
5. Never print or store a secret in chat. Sign-ins happen in the browser and I approve them.
6. If a step fails, look it up in the guide's Troubleshooting table, say what you tried, and tell me what changed.

Acknowledge these rules, then wait for my first stage prompt.
```

---

## 2. The one-prompt version (build everything)

```text
Build the whole Stage A of the Reference Control Plane in reference-control-plane\README.md, using the scripts in
reference-control-plane\scripts. Follow the Parts in order. Use the context and ground rules I gave you.

1. Part 1: create scripts\config.ps1 from the example with my values, then run 10-create-landing-zone.ps1.
   Show me the three hubs and the Entra diagnostic setting.
2. Part 2: STOP and give me the exact Defender portal clicks. Wait until I say it is done.
3. Part 3: create a throwaway test agent so Entra records are produced. Show me the records arriving in the
   entra-agent-identity hub (Data Explorer or an Event Hubs read).
4. Part 5: STOP and tell me every role and permission 30-deploy-viewer.ps1 will grant and the monthly cost.
   Ask me to confirm. Then run it.
5. Open the hosted viewer URL in the browser (I will sign in), and report each plane's state, record count
   and delay with a screenshot. Confirm that an unsigned request gets 401 or a redirect.
6. Part 6: write a five-line status for the five planes that I can read out, saying plainly what is proven,
   waiting, or failing. Do not call anything production-ready.
7. Remind me how to tear it down (Part 7) and offer to do it.

Never skip a proof. If something is not delivering, say which plane and why.
```

---

## 3. Stage prompts (one at a time)

### Stage 1: Check the tenant (read-only) (Part: Prerequisites)

```text
Do a read-only readiness check of tenant <TENANT_ID> and subscription <SUBSCRIPTION>. Do not create, change or delete
anything. Report: (a) which Agent 365 related licenses are present and how many seats are free, (b) how many Entra agent
identities and agent blueprints already exist (names and counts only), (c) existing Entra diagnostic settings and where they
send data (do NOT edit them), (d) existing Event Hubs namespaces (do not use them), (e) Azure policy assignments that could
block a deployment, (f) whether the resource providers Microsoft.EventHub, Microsoft.Web and Microsoft.OperationalInsights are
registered. Show the commands you ran and put the result in a table with a "what this means for the build" column.
```

### Stage 2: Landing zone (Part 1)

```text
Part 1. Copy scripts\config.example.ps1 to scripts\config.ps1 and fill it from my context (names must be globally unique,
lowercase). Show me the file with any secret-like values hidden. Then run scripts\10-create-landing-zone.ps1. Afterwards prove
it: list the three event hubs with partition count and retention, and show the Entra diagnostic setting
rcp-eval-entra-agent-identity with the categories it sends. Confirm that no existing diagnostic setting was changed.
```

### Stage 3: Defender streaming (Part 2, human step)

```text
Part 2. Give me the exact Defender portal steps to stream to my Event Hubs namespace, hub defender-agent-security, and tell me
which tables to tick (AlertInfo, AlertEvidence, BehaviorInfo, BehaviorEntities, CloudAppEvents and any agent table) and which noisy
Device tables to leave off. Open the portal in the browser if you can and wait for me to sign in. When I say it is done, check
that records arrive in the defender-agent-security hub and list the tables you see, with counts.
```

### Stage 4: Create a test agent and watch Entra (Part 3)

```text
Part 3. Create one throwaway agent named <AGENT_PREFIX>-Agent so Entra produces records (use the Agent 365 CLI or the Entra
admin center, whichever I can sign in to). Do not give it any secret. Then read the entra-agent-identity hub and show me the audit
events for it (add application, add sponsor, add service principal, consent) and any sign-in. Show the agentType field and the
correlationId on at least one audit record and one sign-in record. State how many minutes after creation the first record arrived.
```

### Stage 4b: Add a third-party connected platform agent (Part 3b)

```text
Part 3b. I want one third-party agent in the evaluation: an Amazon Bedrock AgentCore agent connected to Agent 365. Read
connected-platform\README.md first. Before creating anything in AWS, tell me which account (last four digits) and Region you are
signed in to and run the read-only list call from the script. If an AWS Organizations service control policy denies AgentCore,
STOP and show me the exact error and the policy id; do not try other Regions, roles or accounts without asking me. If it works,
build the agent with 10-create-agentcore-demo.ps1, then connect it in the Microsoft 365 admin center with a stored credential
(paste the key from the key file through the clipboard, never into chat), sync it, and report: the registry row (platform,
status, owner, Entra agent ID), the row in the Copilot package catalog API, the CloudTrail calls Agent 365 made, and whether
the Activity tab shows anything. Then run a broker package.block on it and tell me whether the AWS runtime changed. End by
asking whether to tear it down.
```

### Stage 5: Trigger a Defender detection (Part 2, step 5)

```text
On the test device with Defender for Endpoint AI agent runtime protection, I will trigger the harmless prompt-injection test
string. Wait for me to say it is blocked. Then find that event in the defender-agent-security hub and show me its table, ActionType,
ThreatName, event time, time received by the service and the difference in seconds. Tell me whether an AlertInfo or BehaviorInfo
record also arrived.
```

### Stage 6: Optional probe app and local viewer (Part 4)

```text
Part 4 (optional). Tell me exactly which read-only application roles scripts\20-create-probe-app.ps1 will grant, and that the disable
action is not granted. Ask me to confirm. Run it, then confirm the secret file is OUTSIDE the repo and any synced folder (show the
path only, never the contents). Build the local viewer config from viewer\config.example.json, start the viewer on 127.0.0.1:8750,
and show me a screenshot of the five tiles.
```

### Stage 7: Host the viewer (Part 5)

```text
Part 5. Before running anything, list every role and permission scripts\30-deploy-viewer.ps1 will grant to the managed identity,
every user it will assign to the sign-in app, and the monthly cost of the App Service plan. Ask me to confirm. If the plan fails for
quota, change ViewerPlanRegion, tell me what you changed, and re-run. After it finishes, prove two things: (1) an unsigned request
to the app returns 401 or a redirect, and (2) I can open it signed in. Do not paste the sign-in secret anywhere.
```

### Stage 8: Verify the hosted viewer and report (Part 6)

```text
Open the hosted viewer signed in as me. For each of the five planes report the state, record count, median delay and any error
text, with a screenshot. For any plane that is not delivering, read its "Not delivering yet" stage note and tell me what has to happen
next. Then write the five-line status I can say out loud to an audience, saying plainly what is proven, waiting or failing. Include
the registry API status as shown, and do not call anything production-ready.
```

### Stage 9: Check the Purview and registry planes (Part 6)

```text
Check planes 4 and 5. For Purview, tell me whether the audit feed subscriptions are enabled, how many content blobs were seen and
how many records were dropped as out of scope, and show five example records that match my AgentPatterns (operation, workload,
AgentId). For the registry, show the agent identities listed and the HTTP status of each registry-related API the tile reports. If
agentRegistry returns 502, record it in FINDINGS.md under Plane 5 with the date, and do not retry more than three times.
```

### Stage 10: Add the action broker, the write side (Part 5b)

```text
Part 5b. I want the control plane to send commands back as well as read. Before running anything, read broker\README.md and list:
every Graph application role scripts\40-deploy-broker.ps1 will grant to the broker's managed identity, which of them are tier 2
(Conditional Access), the BrokerScope regex it will use to limit which agents and packages it may touch, and the users who will be
approvers. Ask me to confirm. Run it WITHOUT -EnableTier2 first. Then prove, with the evidence in the broker page and the viewer:
(1) an unsigned request returns 401 or a redirect; (2) a tier 0 command (tag a Defender incident) runs and the tag reads back;
(3) a tier 1 command (disable one test agent identity) shows as a proposal with its before state and exact request, runs only after
I approve it, reads back as disabled, and the viewer shows an "Update service principal" record from the broker's identity; (4) I
can undo it with the matching enable command; (5) a target outside BrokerScope is refused. Use only the test agent I name. Stop and
tell me if anything is unverified.
```

### Stage 11: Containment tests: package block and Conditional Access (Part 5b)

```text
Use the broker. (1) Block the Agent 365 package of the test agent, wait 60 seconds, then report the state of BOTH the package and its
agent identity, then unblock it and report both again. Say plainly whether the two move together. (2) Re-run
scripts\40-deploy-broker.ps1 -EnableTier2, then create the Conditional Access quarantine policy for the test agent in report-only
mode, confirm it reads back as enabledForReportingButNotEnforced and shows in the viewer as "Add conditional access policy", and
release it. A tier 2 command needs a second approver: tell me when it needs one and wait. Never use enforce mode without my explicit
approval, and finish by confirming the test agent is enabled, the package is unblocked and no RCP-Quarantine policy is left.
```
### Stage 11c: Build the Stage B landing zone and prove the Entra plane (Part 5a)

```text
Part 5a. Read STAGE-B.md. Before creating anything, check and tell me: (1) the App Service plan SKU (it must be Basic or higher,
not Free), (2) that the PostgreSQL Burstable SKU is actually creatable in the Region I chose, by creating a throwaway server in a
separate resource group first, and (3) the monthly cost of the database and any plan upgrade. Ask me to confirm before upgrading
the plan or creating the database. Then run scripts\50-deploy-core.ps1. When it is up, prove the gate: make a registered agent
identity sign in as itself (60-agent-signin.ps1), and show me, with timestamps, the same sign-in in the Event Hub record, the raw
table, the canonical table and the UI, including the agent ID and blueprint ID. Report Entra's delay to the hub and the control
plane's own delay separately. If an agent sign-in cannot be produced, stop and tell me; do not relabel an ordinary user sign-in as
an agent sign-in.
```

### Stage 11d: Add the other four planes and prove all five for one agent (Part 5c)

```text
Part 5c. Read STAGE-C.md. Before changing anything, tell me and wait for my approval: (1) the new resources (Log Analytics
workspace, Application Insights, export rule, in the same Region as the Event Hubs namespace) and their monthly cost, and (2) the one
Defender change (streaming category AIAgentsInfo): save the current settings to a file outside the repo first and tell me where. Then
run scripts\50-deploy-core.ps1. Run the SDK test agent (sdk-agent\agent.py) as the registered agent identity, then use the
coverage view for that agent ID and show me, per plane, the record count, first and last record time and the delay. Do not count a
Defender inventory snapshot as a detection; say what it is. Check that prompt text and tool arguments are not stored in the raw
records. If a plane has nothing for the agent, stop and tell me which one and what you checked. Do not store prompt or response
content.
```

### Stage 11e: Access logging (Part 5d)

```text
Part 5d. Read ACCESS-LOGGING.md. Tell me before you run anything that the first run restarts the PostgreSQL server once (about 1 to 2
minutes) and what it costs, and wait for my approval. Then run scripts\50-deploy-core.ps1. Prove each layer with evidence: (1) as a
signed-in user, list records, open one raw record and open the access log, and show me those three rows with the user, address,
target and status; (2) as the database administrator, try UPDATE, DELETE and TRUNCATE on access_log and show that all three are
refused; (3) after a few minutes, show the same administrator statements in the pgaudit records and a database connection in the
Log Analytics workspace (PGSQLServerLogs), and a web request in AppServiceHTTPLogs. Check that an open page does not write a row
every 20 seconds. Remove any temporary database firewall rule you add, and confirm it is gone.
```

### Stage 11f: Transactions, estate and reconciliation (Part 5e)

```text
Part 5e. Read STAGE-D.md and estate/README.md. Before running anything, tell me what it changes (new tables, the owner and sponsor
read in the registry poller, the User.ReadBasic.All read role) and wait for my approval. Then run scripts\50-deploy-core.ps1.
(1) Run 20 scripted transactions with sdk-agent\run-transactions.py as the registered agent identity, and register the manifest with
infra\load-seed.py. Wait for the planes, then use the Transactions view: for each plane report how many of the 20 joined, how many
matched exactly, and what the rest matched on. Do not describe plane 3 or 5 as per-transaction evidence. Count a transaction whose
Purview records are still arriving as not joined and say when you will look again. If any transaction has no spans at all, check
Log Analytics before blaming the control plane, and tell me what you find (the SDK's default sampler can drop transactions).
(2) Build an approved list with estate\make_approved_list.py, protecting the test agent, load it, and run the Reconciliation view.
Compare the findings with the plan file: show every planned mistake that was reported, any that were missed, and any finding that was
not planned (explain each one). Use no real customer names. Remove any temporary database firewall rule you add, and confirm it is gone.
(3) Live shadow test: run estate\live-shadow-test.py with --sign-in. Report the seconds from creation to each plane's first record
and to the shadow finding, and from the sign-in to the finding turning high. Say which planes did not see the new agent. Then delete
the test agent identity, wait for the Entra removal record, and show that the estate marks it deleted and it is no longer reported.
```

### Stage 11g: Keep the control plane up through an automatic shutdown (Part 5f)

```text
Part 5f. Read KEEPER.md. First look in the subscription's activity log for what stops or shrinks resources on a schedule (who, when,
which operations) and tell me. Tell me what the keeper will cost and what role it gets (Contributor on the resource group only), and
wait for my approval. Then run scripts\55-deploy-keeper.ps1. Prove it works: stop the database and drop the App Service plan to Free
(switch Always On off first, a plan cannot go to Free with it on), run the keeper's trigger, and show the plan, Always On and the
database state before and after, and the run history. Put everything back as it was if a repair does not happen. Do not touch
virtual machines.
```

### Stage 11h: Containment drills S3, S4 and S5 (Part 5g)

```text
Part 5g. Read STAGE-E.md and broker/README.md. Tell me before you start what each drill will do (S3: a tool call outside the agent's
approved list; S4: a bulk export call that the MCP firewall blocks; S5: the Defender prompt-injection test string on the managed
device), which agent identity each would disable, and that S4 and S5 need me in a signed-in session on the device (do not run them
as SYSTEM; the firewall does not apply). Add the tool-call rule and the GSA rule, deploy the broker, and grant its read roles. Run
each drill with a stopwatch: record the time of the action, when the telemetry is readable, when the broker proposes, the wait for me,
approve to verified and the Entra audit record. Ask me before every approval. After each approval run sdk-agent\stop-matrix.py (a
new token must be refused; a token issued earlier should be refused too) and then propose and approve the enable to undo it. Put
every cooldown back to its normal value, deallocate the device VM and remove any temporary firewall rule when you are done.
```

### Stage 11b: Risk signal proposes containment (Part 5b)

```text
Use the broker. Confirm the signals watcher is running (last poll, no error) and show me its rule. Then replay one existing Defender
prompt-injection alert id as a new signal and show the proposal it creates: who requested it (signal-watcher), the exact request, the
target agent identity, and that nothing has run. Prove it cannot affect a device or user account (list the actions an automatic
proposal is allowed to use). Do NOT approve it. Wait for me. After I approve it, report the timing line (activity to alert, alert to
broker, waiting for a person, approve to verified, approve to Entra audit record), confirm the viewer shows the matching Entra
record, then propose the undo and wait for my approval again.
```

### Stage 12: Tear down and cost (Part 7)

```text
I am finished. Tell me what 90-teardown.ps1 will remove (the Entra diagnostic setting, the rcp-viewer-auth, rcp-broker-auth and rcp-probe app
registrations, and the resource group) and what it will not (any RCP-Quarantine Conditional Access policy, incident tags, the Defender streaming setting and the Purview subscriptions). Ask me
to confirm by typing the resource group name. Run it, then prove it worked with az group exists, az ad app list for both app names,
and the Entra diagnostic settings list. Remind me to delete the Defender streaming setting in the Defender portal and delete the
probe secret file, and tell me the cost that is left (it should be about $0).
```

---

## 4. Troubleshooting prompts

### A plane is not delivering

```text
The <PLANE> tile is not delivering. Work out why in this order: is the source configured (diagnostic setting, Defender streaming,
Purview subscription, Graph role), is the identity allowed to read it (role assignment, propagation delay), is anything arriving in the
Event Hub itself, and is the viewer's filter hiding it (AgentPatterns, "Agent activity only"). Show the evidence at each step and fix
only what is in this repo's scope. Tell me what you changed.
```

### The viewer is reachable without signing in

```text
Check whether https://<VIEWER_APP>.azurewebsites.net answers an unsigned request with anything other than 401 or a redirect. If it
does, stop the app immediately (az webapp stop), show me az webapp auth show, fix the sign-in settings, redeploy, and prove an
unsigned request is now refused. Tell me how long it was exposed and what it could have shown.
```

### A scripted transaction shows "none" in some plane

```text
Transaction <TX_ID> shows none in plane <N> in the Transactions view. Work out why in this order: has enough time passed for that plane
(Entra and Purview can take several minutes), is the record in the raw store under another session or trace ID, is it in Log Analytics
(for plane 2, query AppDependencies for the session ID) or still in the Event Hub, and did the agent print the same session ID it was
given. If the spans are missing from Log Analytics itself, the loss happened in the agent: check the trace sampler. Show the evidence
at each step and tell me whether it is delay, a mapping gap, or loss before delivery. Do not change the join rules to make it pass.
```

### Quota or role errors

```text
The script failed with: <PASTE ERROR>. Decide whether it is a quota problem, a missing directory role, or a role propagation delay.
Suggest the smallest fix (another region, a role I need, or waiting two minutes and retrying), explain it in plain English, and apply it
only after you tell me what it is.
```

### Explain it to me

```text
Explain the five data planes using agent365-data-planes\README.md. Use an analogy a security manager would follow, say which
question each plane is the authority for, and tell me which two identifiers might join Entra records to Agent 365 records.
```

---

## 5. Prompt for the live demo

```text
I am about to show the Reference Control Plane viewer to <AUDIENCE>. Open it and, in this order, point out: (1) the five tiles and
what question each plane answers, (2) the agent-creation events in the Entra feed, (3) the Defender block of the prompt-injection
test, (4) the agent identities in the registry tile and the live status of the registry API, (5) any plane that says "Not delivering
yet" and the stage that fills it. Keep each point to two sentences, say plainly which planes are proven and which are waiting, and do
not show any sample agents unless I ask.
```

---

## Tips for writing your own prompts

- **Say the goal and the guardrails together.** "Do X, but ask before anything that costs money, grants a role or deletes."
- **Name the Part and the script.** Scout works best when it can read the guide and run the scripts instead of inventing commands.
- **Ask for evidence.** "Show the output" beats "tell me it worked".
- **Give it the error text.** Paste the whole error rather than describing it.
- **Do the sign-ins yourself.** Scout opens the browser; you approve the prompt. Never share keys or passwords in chat.
