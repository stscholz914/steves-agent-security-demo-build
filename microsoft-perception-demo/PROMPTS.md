# Build it with Scout: copy-paste prompts

These prompts let an AI agent such as **Microsoft Scout** (or any agent that can run commands and drive a browser) do the work in [`README.md`](README.md) for you. You stay in charge of what only a human can do: **signing in, approving passkey or MFA prompts, and confirming anything that grants a permission, costs money, or triggers a security response.**

> **Safety rules that apply to every prompt below**
> - Use a **lab tenant**, never production. The simulation deliberately raises alerts and can trigger Defender automatic response.
> - **Never paste passwords or tokens into the chat.** Sign in through the browser when Scout asks, and approve the passkey or MFA prompt yourself.
> - Scout must **ask before it grants a role or permission, starts a billable Perception session, or changes a tenant-wide setting** such as the Triage Agent's supported alerts.
> - Scout must **never run the live simulation as an administrator account.** Use the end-user account, or run it through `az vm run-command`.
> - Scout must **check which account the browser is signed in to** (the account menu) before it works in a portal, and sign in with the lab admin if a different account is shown.
> - Ask Scout to **show real command output or a screenshot as evidence** for each stage.
> - Replace every `<PLACEHOLDER>` before you send a prompt.

---

## 1. Context block (paste this first)

```text
I am building a Microsoft Perception demo from this guide: https://github.com/stscholz914/steves-agent-security-demo-build
(folder microsoft-perception-demo). Download the repo into the current folder and read that folder's README.md.

Facts:
- Lab tenant ID: <TENANT_ID>. Subscription: <SUBSCRIPTION_ID>.
- Admin account for setup: <ADMIN_UPN>. End-user account for the live demo: <END_USER_UPN>.
- End-user VM: <VM_NAME> in resource group <VM_RESOURCE_GROUP>. It is Entra joined and onboarded to Defender for Endpoint.
- I am not a Defender expert. Explain what you are doing in plain English as you go.

Rules:
1. Work one stage at a time, in the README's Part order, and say which Part you are on. Wait for me to say "next".
2. Before using any portal, open the account menu and tell me which account is signed in. If it is not <ADMIN_UPN>, stop and
   sign in again with login_hint. I approve passkey prompts.
3. Ask me before you grant any permission, start a Perception session, or change a tenant setting.
4. Never run the attack simulation as <ADMIN_UPN>. Use az vm run-command (as SYSTEM) to seed data, and leave the live run to the end user.
5. Show real command output or a screenshot as evidence. Never print tokens or secrets.
6. If something fails, read the README's Troubleshooting table, say what you tried, and tell me what changed.

Reply "ready" and wait.
```

---

## 2. The one-prompt version (build everything)

```text
Build the Microsoft Perception demo from microsoft-perception-demo\README.md, Parts 1 to 7, using my context block.
1. Part 1: create scripts\config.ps1 from the example with my values. Confirm config.ps1 is git-ignored.
2. Part 2: run 00-readiness-check.ps1 and show me the licence, VM and Defender for Endpoint results.
3. Part 3: STOP and ask me. Then, in the Defender portal as <ADMIN_UPN>, confirm Perception is set up, list every agent and its
   status, and turn on all five supported alert families for the Triage Agent. Show a screenshot of the result.
4. Part 4: copy the Recon Agent's Agent ID from the portal into config.ps1, tell me every permission 10-grant-recon-agent.ps1 will
   grant, and ask me to confirm. Then run it.
5. Part 5: run 30-deploy-vm-kit.ps1 and show me the files and shortcuts on the VM.
6. Part 6: run 40-run-attack-sim.ps1 and 20-seed-cloud-sample-alerts.ps1. After 10 minutes run 50-show-alerts.ps1 and tell me
   which incident holds the VM's alerts.
7. Part 7: ask me, then start Investigate attack on that incident, Investigate attack on a sample-alert incident, Extract threat
   intelligence on <THREAT_ARTICLE_URL>, and Identify attack paths on my subscription. Answer the Recon scope question with a broad
   read-only inventory, show me the plan and wait for my approval.
8. Give me a five-line status of what is proven, waiting or failing. Do not run Part 8, the live demo.
Never skip a proof. If something is not working, say what and why.
```

---

## 3. Stage prompts (one at a time)

### Stage 1: Get the files and set my values (Part 1)

```text
Clone the repo if you have not already. Copy microsoft-perception-demo\scripts\config.example.ps1 to config.ps1 and fill it in with
tenant <TENANT_ID>, subscription <SUBSCRIPTION_ID>, VM <VM_NAME> in <VM_RESOURCE_GROUP>. Leave ReconAgentObjectId for later. Show me
the file with nothing secret in it and confirm config.ps1 is git-ignored.
```

### Stage 2: Readiness check (Part 2)

```text
Run scripts\00-readiness-check.ps1. Tell me in plain English whether I have an E5 or E7 licence with free seats, whether the VM is
running, whether Defender for Endpoint is onboarded and healthy on it, and when it last reported in. Do not change anything.
```

### Stage 3: Perception and Triage Agent setup (Part 3)

```text
Sign in to the Defender portal as <lab admin UPN> (use login_hint, and check the account menu shows the lab tenant, not a
corporate profile). If Perception says "Ask your administrator to set up Perception", check in Entra whether that account holds
Security Administrator; if not, tell me and, once I agree, assign it as Active and permanent. Then run Set up Perception: show me the
pay as you go subscription and resource group before you select Enable pay as you go, leave the Defender RBAC list alone, keep every
agent and the default permission settings, wait for the agents to reach Ready (Recon will say Configuration needed), and Start Perception.
Then open Perception and tell me whether setup is done. List every agent with its
status. Then open the Triage Agent, select Edit under Supported alerts for automatic runs, and tell me what is on and off. Ask me,
then turn on cloud, identity, cloud app and endpoint alerts, update, reload and show me all five Activated. Also tell me whether any
Conditional Access policy targets all agent identities or agent users.
```

### Stage 4: Recon Agent permissions (Part 4)

```text
Open Perception > Agents > Recon Agent and copy the Agent ID from the Identity section. Put it in config.ps1 as ReconAgentObjectId
and list my subscription in ReconSubscriptionIds. Tell me the eight Graph permissions and four Azure roles that 10-grant-recon-agent.ps1
will grant, and ask me to confirm. Then run it and show the output.
```

### Stage 5: End-user kit on the VM (Part 5)

```text
Run scripts\30-deploy-vm-kit.ps1. Show me the files in C:\PerceptionDemo and the two shortcuts on the Public Desktop of <VM_NAME>.
Open Invoke-PerceptionAttackSim.ps1 on the VM and tell me in plain English what each of the four stages does. Confirm every
download or command target is 127.0.0.1.
```

### Stage 6: Seed endpoint alerts (Part 6)

```text
Run scripts\40-run-attack-sim.ps1 (it runs as SYSTEM through az vm run-command, so do NOT run it as an admin user). It takes about two
minutes. If it takes much longer, tell me; do not start another run-command until it finishes. After 10 minutes run
scripts\50-show-alerts.ps1 and tell me the incident number that holds the VM's alerts and the alert titles.
```

### Stage 7: Seed cloud sample alerts (Part 6)

```text
Run scripts\20-seed-cloud-sample-alerts.ps1. Then in the Defender portal list the new [SAMPLE ALERT] incidents and tell me which
incident IDs they are. Explain that several may be merged into one multi-stage incident.
```

### Stage 8: Investigate the real incident (Part 7)

```text
Ask me first. Then, in Perception > Playbooks, start Investigate attack on incident <REAL_INCIDENT_ID>. Wait for it to finish
(about 10 minutes) and read me the summary, the verdict and the techniques it found.
```

### Stage 9: Investigate a sample incident for contrast (Part 7)

```text
Ask me first. Start Investigate attack on sample-alert incident <SAMPLE_INCIDENT_ID>. When it finishes, tell me the verdict and why,
and compare it with the real incident's verdict in two sentences I can use in the demo.
```

### Stage 10: Threat intelligence (Part 7)

```text
Ask me first. Start Extract threat intelligence with <THREAT_ARTICLE_URL> (type the URL, press Enter, pick the suggestion, Start).
If the session has not moved from its first step after 20 minutes, stop it and start a new one. When it finishes, summarise the
indicators and hunting queries. Do not save any detection rule.
```

### Stage 11: Recon, attack paths (Part 7)

```text
Ask me first. Start Identify attack paths on subscription <SUBSCRIPTION_ID>. When it asks what kind of reconnaissance to run, propose
"broad inventory and exposure with emphasis on identity and access relationships and public-facing resources" and wait for my OK.
When it shows the plan, read it to me. It must be read-only. Approve with Yes and Submit only after I confirm.
```

### Stage 12: Pre-flight for the live demo (Part 8)

```text
Run a pre-flight for the live demo. Confirm: the VM is running and not isolated (50-show-alerts.ps1), the account I will run the
simulation as is NOT an administrator and is not currently contained (Action center > History), the kit and both shortcuts are on
the VM, and the finished sessions from Stages 8 to 11 are in Perception > Sessions. Give me a green, amber or red for each.
```

---

## 4. Troubleshooting prompts

### The simulation was blocked mid-run

```text
The simulation printed "Access is denied" starting powershell.exe or cmd.exe. Do not rerun it. Open Action center > History in the
Defender portal and tell me every action Defender took (isolate device, contain user, disable user), with times and statuses. Then
run 50-show-alerts.ps1 and tell me the incident. Do not undo anything until I say so.
```

### Release isolation and containment

```text
I want the VM and the account usable again. Run scripts\91-release-isolation.ps1 and confirm with 50-show-alerts.ps1 that an
Unisolate action Succeeded. Then in Action center > History open the Contain user action, select Undo and confirm. Show me the
"Release user containment" row. Do not touch any other action.
```

### The run-command is hung

```text
az vm run-command on <VM_NAME> has not returned for more than 10 minutes. Do not start another legacy run-command (they run one at a
time). Create a managed run command (az vm run-command create) that stops bitsadmin.exe and runs "bitsadmin /reset /allusers", show me
its output, then delete that managed run command.
```

### A session is stuck

```text
Open Perception > Sessions. For every session that is In progress or Waiting for input, open it and tell me which step it is on and
whether it is asking me a question. If a session has shown no new activity for 20 minutes, tell me and ask whether to stop it and
start a new one.
```

---

## 5. Reset and tear down

```text
Reset the Perception demo. 1) Run scripts\90-cleanup-vm.ps1 and show me that the scheduled task, Run key, exclusion and staging
folder are gone. 2) Show me every Defender incident from the demo and ask me which to resolve. 3) Tell me every permission and Azure
role I granted the Recon Agent and ask whether to remove them. 4) Show Perception > Cost & Usage. Do not delete anything without
asking.
```

---

## 6. During the live demo

```text
I am about to run the Perception demo. Give me a one-page cheat sheet: the order of the seven steps in README Part 8, the portal
page for each, the one sentence to say at each step, and the undo steps if attack disruption isolates the VM. Keep it to one screen.
```
