# Microsoft Perception: a SOC and exposure demo with a real attack on an end-user VM

A hands-on build guide. By the end you will have a Defender tenant where **Microsoft Perception's agents have real work to do**: a Windows VM that plays the end user and generates genuine Defender for Endpoint alerts, Defender for Cloud sample incidents for the cloud side, every Perception agent set up, and a 25-minute demo flow that runs the playbooks on that data.

**Time:** about 2 hours, most of it waiting for portal pages and alerts. The agent sessions run for 10 to 30 minutes each.
**Cost:** Perception is billed pay as you go per session. The VM is a normal Azure VM. Nothing else is created.

> **Status:** verified on 14 December 2026 in a Microsoft 365 E5 tenant. Perception is new and moving fast. Names, agents, playbooks and what appears in the portal change. Treat the portal steps as a map, not a contract.

---

## What this shows

Microsoft Perception is an agentic security system in the Defender portal: red agents find exposure, blue agents triage and investigate, green agents plan fixes, and playbooks chain them. This demo lights up each part with data you control.

| Part of Perception | What you show | Data it works on |
|---|---|---|
| **Triage Agent** | Alerts classified as true or false positive, with reasoning, an `Agent` tag on the incident | Real endpoint alerts from the VM, plus cloud sample alerts |
| **Attack Investigation Agent** (playbook *Investigate attack*) | The attack story: timeline, techniques, affected assets, verdict | The VM's incident, and a sample-alert incident for contrast |
| **Threat Intelligence Agent** (*Extract threat intelligence*) | Indicators, techniques and hunting queries from a public threat article | Any Microsoft threat blog URL |
| **Detection Authoring Agent** (*Detect emerging threats*) | New detection rules proposed with estimated alert volume | Same article |
| **Recon Agent** (*Identify attack paths*) | Read-only map of identities, exposure and attack paths in your Azure subscription | Your subscription |
| **Posture Prioritization Agent** (*Plan for posture remediation*) | What to fix first, and why | Your tenant and subscription |
| **Attack disruption** (Defender XDR, not an agent) | Defender isolates the device and contains the user mid-attack | The end-user run of the simulation |
| **Governance** | Agent identities, permissions, approvals, cost and usage | Perception > Agents, Cost & Usage |

### The pieces

```mermaid
flowchart LR
    U[End user on the VM] -->|runs simulation| V[Windows VM<br/>Entra joined, MDE onboarded]
    V -->|real alerts| D[Defender XDR incidents]
    S[Defender for Cloud<br/>sample alerts] --> D
    D --> T[Triage Agent]
    D --> I[Attack Investigation Agent]
    A[Threat article URL] --> TI[Threat Intelligence + Detection Authoring]
    AZ[Azure subscription] --> R[Recon + Posture Prioritization]
    T & I & TI & R --> P[Perception sessions, outputs, cost]
```

---

## Prerequisites

- A **lab tenant**. Do not use production: the simulation deliberately triggers alerts and Defender automatic response.
- **Microsoft 365 E5 or E7** licences. In eligible tenants Perception shows in the Defender portal navigation.
- Roles: **Security Administrator** (sets up the agents), **Privileged Role Administrator** (grants the Recon Agent's Graph permissions), **Role Based Access Control Administrator** on the subscription (Recon's Azure roles). A Global Administrator covers the last two but **not the first**: Perception setup needs the **Security Administrator** role assigned to the account (see Part 3, step 1).
- An Azure subscription where the same account is **Owner**, in the tenant. Pay as you go (Part 3, step 3) bills to it and the portal only lists subscriptions you own.
- **Microsoft Defender XDR** with unified RBAC active for at least one workload. For the best experience, **Defender for Cloud** with CSPM and Servers Plan 2 (Recon and Posture agents read it) and Defender for Servers on the VM subscription.
- A **Windows 11 (or Windows Server) Azure VM**, **Entra joined and onboarded to Defender for Endpoint**, with the Defender Antivirus in Normal mode and real-time protection on. This is the "end-user device".
- A demo end-user account that can sign in to that VM.
- On your PC: **PowerShell 7** and the **Azure CLI**, signed in to the lab tenant (`az login --tenant <TENANT_ID>`).

---

## What I found (read first)

These cost me the most time. They are the difference between a smooth demo and a confusing one.

1. **Run the live simulation as the end user, never as your admin.** Run in the end user's session, the simulation triggered Defender's **automatic attack disruption** within about two minutes: it **isolated the VM** and **contained the account** (it also tried to disable the account, which failed for an administrator). That is a great "during the attack" moment, but it blocks the next run, and an isolated device stops RDP and reporting. Undo steps are in [Reset](#reset-and-tear-down). Run through `az vm run-command` (as SYSTEM) it did **not** trigger disruption, so use that to pre-seed data.
2. **New alerts join an existing incident on the same device.** My simulation added 24 alerts to an incident created days earlier, not to a new one. Do not assume the newest incident number. `50-show-alerts.ps1` shows which incident the alerts belong to.
3. **Defender for Cloud sample alerts can merge into multi-stage incidents.** Defender XDR correlated several sample alerts into one "multi-stage incident on multiple endpoints". The Attack Investigation Agent classified it **False Positive**, medium confidence, because it recognised simulator telemetry. Treat that as a feature: run *Investigate attack* on both the real incident and the sample one to show the agent does not invent a story.
4. **Auto-triage is phishing only by default.** Turn on the other alert families (Part 3).
5. **The Recon Agent starts as "Unknown".** Setting up its agent identity is not enough. It also needs Graph and Azure permissions (Part 4).
6. **Sessions ask questions.** The Recon playbook asks what kind of reconnaissance to run and then shows a plan to approve. A session that sits at "Waiting for input" is waiting for you, not stuck.
7. **A threat intelligence session can sit on its first step for 20+ minutes.** If it has not moved, stop it and start a new one.
8. **The Web App Pen Test Agent and Web App Risk Reduction Agent may not be in your tenant.** They were a limited public preview that needed an invitation, an internet-facing target and a DNS TXT record on a domain you own, so they are not part of this build.
9. **The *Investigate attack* playbook had no Automation section in my tenant**, so I started investigations manually.
10. **Your own antivirus will flag the simulation script** if it contains the literal EICAR or AMSI test strings. The kit builds those strings at run time so the file itself is clean. Do not "simplify" that.
11. **`bitsadmin /transfer` against a closed port retries forever** and hangs `az vm run-command`. The kit bounds it to 10 seconds.
12. **The Defender portal may offer the wrong account** if a corporate profile is cached. Sign in with your lab admin explicitly.
13. **A Global Administrator does not see the setup button.** Perception showed *Ask your administrator to set up Perception* with no **Set up Perception** button until the account was also assigned **Security Administrator**. Assign it in Entra (Part 3, step 1), then reload.

---

## Part 1: Get the files and set your values

```powershell
git clone https://github.com/stscholz914/steves-agent-security-demo-build
cd steves-agent-security-demo-build\microsoft-perception-demo\scripts
Copy-Item config.example.ps1 config.ps1
notepad config.ps1
```

Fill in your tenant ID, subscription ID, the VM's resource group and name. Leave `ReconAgentObjectId` for Part 4. `config.ps1` is git-ignored.

## Part 2: Check readiness (read-only)

```powershell
.\00-readiness-check.ps1
```

You should see an E5 or E7 SKU with free seats, the VM running, `Sense` and `WinDefend` running, `OnboardingState: 1`, `AzureAdJoined: YES`, and the device with a recent `lastSeen`. If `lastSeen` is old and the VM was just started, wait a few minutes and run it again.

## Part 3: Set up Perception and the Triage Agent (portal)

**3a. Enable Perception in the tenant** (about 5 minutes; verified 14 December 2026 as a Global Administrator in a lab tenant).

1. **Make sure your admin has Security Administrator.** In https://entra.microsoft.com go to **Roles & admins > Security Administrator > Add assignments**, select your lab admin, choose **Active** and **Permanently assigned**, enter a justification and **Assign**. Open the **Active assignments** tab and confirm the row. Skip this if the account already holds the role.
2. **Sign in to the Defender portal as that admin.** Open `https://security.microsoft.com/?login_hint=<admin UPN>` (add `&tid=<TENANT_ID>`). If a corporate profile is cached and the portal opens in the wrong tenant, use a private window or clear the site's cookies first, then pick **Use another account**. Confirm the account menu shows the lab tenant before you continue. Select **Perception** in the navigation pane.
3. If you see *Ask your administrator to set up Perception* with no button, the role in step 1 has not applied: wait a minute and reload. When you see *Get Perception ready for your team*, select **Set up Perception** (it prepares for up to a minute).
4. **Step 1, pay as you go:** keep the suggested setup name (`perceptionpayasyougo`), pick the cloud subscription you own and the resource group, optionally select **Estimate costs**, then **Enable pay as you go**. Wait for *Pay as you go is enabled for the selected subscription* and select **Next**. Without this, every Perception experience is blocked.
5. **Step 2, connect security workloads:** the list shows Defender RBAC **Active** or **Not active** per workload. At least one must be Active. Select **Next**. Only use **Manage Defender RBAC** if you mean to switch a workload to unified RBAC, because that changes who can see that workload's data today.
6. **Step 3, set up agents:** leave every agent and the three permission settings at their defaults (dynamic run access on, all device groups, Sentinel data), then select **Set up agents**. It runs one agent at a time and takes about 1 to 2 minutes. Six agents reach **Ready**. The **Recon Agent** ends as **Configuration needed**, which is expected (Part 4).
7. Select **Start Perception**. You land on **Perception > Sessions** with the playbook picker.

**3b. Check and tune**

1. **Perception > Agents** should list the agents as **Active**. The Recon Agent will show **Unknown** or *Configuration needed* with a notice that it needs more configuration. That is Part 4.
2. Open the **Triage Agent**. Under *Supported alerts for automatic runs* select **Edit**, turn on **Cloud**, **Identity**, **Cloud app** and **Endpoint** (email and collaboration is already on), then **Update**. Reload and confirm all five show *Activated*.
3. Setup created a Microsoft Entra agent identity and agent user per agent. Check there is no Conditional Access policy or identity clean-up (including the Entra Agent ID default inactivity policy) that blocks or disables **all agent identities or agent users**. If one does, agent sessions fail.

> If you use Defender for Endpoint **device groups**, add the agent identities (through an Entra security group) to every device group. In my tenant the VM was in the ungrouped bucket, which the agents can read.

## Part 4: Give the Recon Agent its permissions

1. In the portal open **Perception > Agents > Recon Agent**. Under **Identity**, copy the **Agent ID** (an object ID). Paste it into `ReconAgentObjectId` in `config.ps1`, and put your subscription ID(s) in `ReconSubscriptionIds`.
2. Run:

```powershell
.\10-grant-recon-agent.ps1
```

It grants eight read-only Graph application permissions (`User.Read.All`, `Organization.Read.All`, `GroupMember.Read.All`, `Application.Read.All`, `DelegatedPermissionGrant.Read.All`, `Policy.Read.All`, `RoleManagement.Read.Directory`, `AuditLog.Read.All`) and four Azure roles (Reader, Key Vault Reader, Log Analytics Reader, Security Reader) at subscription scope. These are the same assignments as Microsoft's `ReconAgent-Permissions.ps1` in the Recon Agent setup article. It is safe to re-run.

## Part 5: Put the end-user kit on the VM

```powershell
.\30-deploy-vm-kit.ps1
```

This copies [`kit/`](kit/) to `C:\PerceptionDemo` on the VM and puts two shortcuts on the Public Desktop, both set to **Run as administrator**:

- **Perception Demo - Run Attack Simulation**
- **Perception Demo - Cleanup**

The simulation is safe by design: four stages (discovery, execution, defense evasion, persistence) using Microsoft's documented test patterns, and every download or command-and-control target is `127.0.0.1`. Nothing leaves the machine and no credentials are touched.

| Stage | What it does | MITRE ATT&CK |
|---|---|---|
| 1 Discovery | `whoami /all`, `net user`, `net group "Domain Admins" /domain`, `nltest`, `systeminfo`, `arp`, `netstat`, `cmdkey /list` | T1033, T1087, T1069, T1018, T1016, T1082 |
| 2 Execution | The Defender for Endpoint documented test-alert command, an encoded PowerShell command, the AMSI test sample, an EICAR file | T1059.001 |
| 3 Defense evasion | Adds a Defender exclusion, `certutil -urlcache`, `bitsadmin /transfer` (bounded) | T1562.001, T1105, T1218 |
| 4 Persistence | A scheduled task and a Run key | T1053.005, T1547.001 |

## Part 6: Seed the data

Two sources, so the Defender portal is not empty before the demo.

**Real endpoint alerts** (run as SYSTEM, so no attack disruption):

```powershell
.\40-run-attack-sim.ps1
```

**Cloud sample alerts** (needs the Defender for Cloud plans on):

```powershell
.\20-seed-cloud-sample-alerts.ps1
```

Wait 5 to 10 minutes, then:

```powershell
.\50-show-alerts.ps1
```

Note the **incident number** that holds your VM's alerts. Alerts for the Defender for Endpoint sim typically include *Suspicious PowerShell command line*, *An active 'MpTest' malware was prevented from executing via AMSI*, *'EICAR_Test_File' malware was prevented*, and several *Suspicious behavior by cmd.exe was observed*.

## Part 7: Pre-run the agent sessions

Start these about 30 minutes before the demo so there are finished outputs to show. Each is **Perception > Playbooks > (playbook) > New session**. For an input box that offers suggestions, type the value, press **Enter**, select the suggestion, then **Start session**.

| Playbook | Input | What to expect |
|---|---|---|
| **Investigate attack** | The real incident number from Part 6 | Finishes in about 10 minutes with a report and a verdict |
| **Investigate attack** | A sample-alert incident number | Verdict False Positive, for the contrast story |
| **Extract threat intelligence** | A Microsoft threat blog URL, for example `https://www.microsoft.com/en-us/security/blog/2026/11/06/artex-abuse-expands-as-cybercriminals-target-financial-sector/` | Indicators and hunting queries. Can take 20+ minutes |
| **Identify attack paths** | Your Azure subscription | Asks what to scope. Answer, then approve the plan with **Yes** and **Submit**. Read-only |

Optional: **Detect emerging threats** and **Protect against a threat** with the same article. Saving a proposed detection rule activates it, so only use **Open in wizard** if you mean it.

## Part 8: Run the demo (about 25 minutes)

1. **Why now (3 min).** Attackers now run as teams of AI agents at machine speed. Open Perception and show **Agents** (red, blue, green) and **Playbooks**.
2. **Live attack from the end user (5 min).** RDP to the VM as the demo end user. Right-click **Perception Demo - Run Attack Simulation** and choose Run as administrator. Narrate the four stages as they scroll. Everything targets 127.0.0.1.
3. **Blue agents in the SOC (8 min).** Open the VM's incident and show the correlated alerts. Filter incidents by the **Agent** tag to show what Triage handled, open the Triage card and **View agent activity**. Open the finished *Investigate attack* session: timeline, techniques, affected assets, verdict. Then open the sample-incident investigation to show the agent saying *False Positive* instead of inventing a story.
4. **Attack disruption (2 min).** In **Action center > History**, show **Isolate device** and **Contain user** with source *Attack disruption*. Say: before any analyst opened the incident, Defender already stopped the spread.
5. **Threat-led (5 min).** Show the *Extract threat intelligence* output, then the proposed detections from *Detect emerging threats* with estimated alert volume.
6. **Exposure (4 min).** Show the *Identify attack paths* report, then *Plan for posture remediation*.
7. **Control and cost (2 min).** *Agents > any agent* for its identity, permissions and roles. *Cost & Usage* and *Agent activity* for spend and the audit trail.

## Verify it worked

| Check | Good looks like |
|---|---|
| Agents page | Triage, Attack Investigation, Threat Intelligence, Detection Authoring, Posture Prioritization **Active**. Recon **Active** after Part 4 |
| Triage Agent | All five supported alert families **Activated** |
| Defender incidents | One incident with about 20 or more endpoint alerts from the VM, plus `[SAMPLE ALERT]` cloud incidents |
| Sessions | *Investigate attack* **Completed** with a report, for the real incident |
| Action center (end-user run only) | *Isolate device* and *Contain user* from *Attack disruption* |

## Troubleshooting

| Symptom | Likely cause and fix |
|---|---|
| Perception is missing from the navigation | No E5 or E7 licence in the tenant, or the tenant is not yet eligible. Run `00-readiness-check.ps1`. |
| Recon Agent stays **Unknown** | Agent identity exists but has no permissions. Run `10-grant-recon-agent.ps1` and reopen the agent. |
| `10-grant-recon-agent.ps1` fails on Graph | You need **Privileged Role Administrator**. If your role is eligible in PIM, activate it first. |
| No alerts after 15 minutes | Check `OnboardingState` and `lastSeen` (`00-readiness-check.ps1`). Check Defender Antivirus is not in passive mode. |
| `az vm run-command` hangs | The previous script is still running on the VM (for example an unbounded `bitsadmin`). Run a **managed** run command (`az vm run-command create`) to stop `bitsadmin`, or restart the VM. Legacy run-commands run one at a time. |
| "Access is denied" starting `powershell.exe` or `cmd.exe` mid-run | Attack disruption contained the account. Not a script bug. See Reset. |
| RDP to the VM fails after a run | The device is isolated. Run `91-release-isolation.ps1`. |
| Local antivirus quarantines the script on your PC | The file contains a literal test string. Keep the strings split as in the kit. |
| Investigation says False Positive on the real incident | You picked a sample-alert incident. Use `50-show-alerts.ps1` to find the incident with the VM's alerts. |
| Agent session fails immediately | A Conditional Access policy or identity clean-up is blocking agent identities. Exclude them. |
| Graph or Defender API returns 403 | The Azure CLI token lacks the API scope. Use the portal for that step. |

## Reset and tear down

1. On the VM (or remotely): `.\90-cleanup-vm.ps1` removes the scheduled task, Run key, Defender exclusion and staging files. Add `-RemoveKit` to delete `C:\PerceptionDemo` and the shortcuts.
2. If attack disruption fired: `.\91-release-isolation.ps1` for the device, and in the portal **Action center > History > the *Contain user* action > Undo** for the account.
3. Resolve or close the demo incidents in Defender. Delete any detection rule you saved from Detection Authoring.
4. Optionally remove the Recon Agent's role assignments (Azure IAM) and Graph application permissions (Entra > Enterprise applications > the Recon Agent > Permissions).
5. Perception usage is billed. Check **Cost & Usage** and set a budget.

## Reference: values from my own build

| Item | Value |
|---|---|
| Date verified | 14 December 2026 |
| Agents Active after setup | Triage, Attack Investigation, Threat Intelligence, Detection Authoring, Posture Prioritization, Identity Risk Reduction (preview). Recon needed Part 4 |
| Playbooks | 10 (Triage alert, Protect against a threat, Detect emerging threats, Investigate attack, Extract threat intelligence, Identify attack paths, Plan for posture remediation, Reduce credential phishing risk, Close identity attack paths used in your environment, Assess identity risks) |
| Endpoint alerts from one simulation run | 24, in one incident |
| Time for alerts to reach the portal | about 1 to 3 minutes after the run |
| *Investigate attack* on the real incident | about 10 minutes |
| Attack disruption on the end-user run | Isolate device and Contain user, about 2 minutes after the run began |

## Further reading

- [Get started with Microsoft Perception](https://learn.microsoft.com/en-us/security/agentic-security/agentic-security-get-started)
- [Perception operations quickstart](https://learn.microsoft.com/en-us/security/agentic-security/perception-soc-quickstart)
- [Set up and manage the Recon Agent](https://learn.microsoft.com/en-us/security/agentic-security/recon-agent-setup)
- [Set up the Web App Pen Test Agent (preview)](https://learn.microsoft.com/en-us/security/agentic-security/web-app-pen-test-agent-setup)
- [Microsoft Perception product page](https://www.microsoft.com/en-us/security/business/microsoft-perception-agentic-system)
- [Test Defender for Endpoint detection (the documented test-alert command)](https://learn.microsoft.com/en-us/defender-endpoint/run-detection-test)

## Build it with Scout

[`PROMPTS.md`](PROMPTS.md) has copy-paste prompts that let Microsoft Scout (or another AI agent) do these parts for you while you approve sign-ins.
