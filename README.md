# Steve's Agent Security Demo Build

This is my repo of **hands-on demo builds for securing AI agents** on the Microsoft security stack. Each demo is a complete, repeatable build guide with the source files and prompts needed to recreate it, so you can stand it up in your own lab and run it yourself.

**It will keep growing.** I add a new folder each time I build a demo I think is worth sharing, so expect more over time.

> **Moved on 15 December 2026.** The builds that are about Microsoft Agent 365 itself (creating an agent with an Entra identity, the Global Secure Access MCP firewall, Purview DLP for Microsoft 365 Copilot, the Agent 365 data planes reference, the observability build and the Reference Control Plane) now live in the [Agent 365 Eval](https://github.com/stscholz914/Agent-365-Eval) repository under `setup/`, next to the 30-day evaluation plan that uses them. This repo keeps the endpoint and SOC demos below. The history of the moved folders is still in this repo's git log.

---

## What's in here

| Demo | What it shows | Main products | Start here |
|---|---|---|---|
| **Claude Code + Defender AI agent runtime protection** | Claude Code on a Windows VM is blocked by Defender for Endpoint when it receives a prompt-injection test string. A local stub model means no Claude subscription or API key is needed. Evidence in the Defender alert, including the prompt text. | Defender for Endpoint AI agent runtime protection (Preview), Claude Code, Defender advanced hunting, Microsoft 365 admin center Agents | [`claude-code-defender-demo/`](claude-code-defender-demo/README.md) |
| **Local Claude Code agent + MCP firewall** | Joins the Defender build above with the [GSA MCP firewall guide](https://github.com/stscholz914/Agent-365-Eval/tree/main/setup/gsa-mcp-firewall-demo) in the Agent 365 Eval repo. A local stub model is extended so Claude Code on the demo VM calls the MCP server through Global Secure Access: list accounts, balance and health are allowed, the PII export is blocked with a Connection ID. A dependency-free script agent runs the same calls and labels each ALLOWED or BLOCKED. Defender still blocks the prompt-injection string on the same agent. | Claude Code, Entra Global Secure Access (Internet Access, TLS inspection, MCP firewall), Defender for Endpoint AI agent runtime protection (Preview), MCP, Node.js | [`claude-codelocal-agent/`](claude-codelocal-agent/README.md) |
| **Microsoft Perception SOC and exposure demo** | A real, safe attack runs on an end-user Windows VM and Defender for Cloud sample alerts add the cloud side. Perception's agents then triage the alerts, investigate the incident (and correctly call a sample-alert incident a false positive), extract threat intelligence from a public article, and map attack paths in your subscription. Includes Defender's automatic attack disruption isolating the device mid-attack, with the undo steps. A kit installs on the VM, scripts grant the Recon Agent its read-only permissions and seed the data, and a 25-minute talk track ties it together. | Microsoft Perception (Triage, Attack Investigation, Threat Intelligence, Detection Authoring, Recon and Posture Prioritization agents), Microsoft Defender XDR, Defender for Endpoint (attack disruption), Defender for Cloud (sample alerts), Microsoft Entra Agent ID, Azure VM | [`microsoft-perception-demo/`](microsoft-perception-demo/README.md) |

### Now in the Agent 365 Eval repository

| Build | Where |
|---|---|
| GSA MCP firewall | [`setup/gsa-mcp-firewall-demo/`](https://github.com/stscholz914/Agent-365-Eval/tree/main/setup/gsa-mcp-firewall-demo) |
| LangGraph agent on Amazon EKS with the Agent 365 SDK | [`setup/langgraph-agent365-kubernetes-demo/`](https://github.com/stscholz914/Agent-365-Eval/tree/main/setup/langgraph-agent365-kubernetes-demo) |
| Purview DLP for Microsoft 365 Copilot | [`setup/purview-copilot-dlp-demo/`](https://github.com/stscholz914/Agent-365-Eval/tree/main/setup/purview-copilot-dlp-demo) |
| Agent 365 data planes reference | [`agent365-data-planes/`](https://github.com/stscholz914/Agent-365-Eval/tree/main/agent365-data-planes) |
| Agent 365 observability build (Plane 2) | [`setup/plane-2-observability-build/`](https://github.com/stscholz914/Agent-365-Eval/tree/main/setup/plane-2-observability-build) |
| Reference Control Plane | [`setup/reference-control-plane/`](https://github.com/stscholz914/Agent-365-Eval/tree/main/setup/reference-control-plane) |

### Which one do I want?

- **Detecting and blocking malicious prompts on the endpoint itself:** start with the Claude Code + Defender demo.
- **Seeing both controls act on one agent (network block on its MCP tool call, endpoint block on its prompt):** start with the Local Claude Code agent + MCP firewall demo, after building the two it joins.
- **Showing Microsoft's agentic SOC (triage, attack investigation, threat intelligence, attack paths) working on a real attack in your own tenant:** start with the Microsoft Perception SOC and exposure demo.
- **Agent identity, network control of agent tool calls, Copilot data protection, or Agent 365 telemetry:** see the Agent 365 Eval repository above.

The Claude Code + Defender demo enforces on the device. The local Claude Code agent demo puts the device control and the network control on the same agent.

---

## Build them with Scout (the easy way)

Every demo has a **`PROMPTS.md`** next to its guide: copy-paste prompts you can give to **Microsoft Scout** (or any AI agent that can run commands and use a browser) so it builds the demo for you while you approve the sign-ins. Pick a demo, open its prompts, and paste.

| Demo | Prompts |
|---|---|
| Claude Code + Defender AI agent runtime protection | [`claude-code-defender-demo/PROMPTS.md`](claude-code-defender-demo/PROMPTS.md): a context block, a one-shot prompt and ten stage prompts |
| Local Claude Code agent + MCP firewall | [`claude-codelocal-agent/PROMPTS.md`](claude-codelocal-agent/PROMPTS.md): a context block, a one-prompt build, nine stage prompts from the CA check to tear-down, troubleshooting prompts and a prompt for the live demo |
| Microsoft Perception SOC and exposure demo | [`microsoft-perception-demo/PROMPTS.md`](microsoft-perception-demo/PROMPTS.md): a context block, a one-prompt build, twelve stage prompts from the readiness check to the live-demo pre-flight, troubleshooting prompts (blocked run, release isolation, hung run-command, stuck session), a reset prompt and a prompt for the live demo |

**How to use them**

1. Get this repository onto the machine Scout runs on (clone it, or download the ZIP) so Scout can read the guide and the source files the prompts refer to.
2. Open the `PROMPTS.md` for your demo. Replace every placeholder (`<ANGLE_BRACKETS>` or `[BRACKETS]`) with your own values.
3. Paste the context block or one-shot prompt into a new Scout chat. Use the step prompts to go one stage at a time, or to repeat a single stage later.
4. Stay in the loop for **sign-ins, MFA and passkey approvals**, and for anything that changes your tenant or costs money. The prompts tell Scout to stop and ask.

**Ground rules:** use a lab tenant, never paste secrets into the chat, and ask Scout to show real command output as evidence. The prompts are the same ones embedded in each guide's README (or its appendix), collected in one place so they are easy to find.

---
## What each demo contains

- A **step-by-step build guide** (`README.md`) with prerequisites and a troubleshooting table.
- The **source files** needed to build it, such as server code, client config and launchers.
- **Copy-paste prompts** to have an AI agent build the demo for you, collected in a `PROMPTS.md` in each demo folder (see [Build them with Scout](#build-them-with-scout-the-easy-way)).

The Claude Code + Defender guide also includes a Word copy, a `kit/` folder of ready-to-copy files, and a reference section with the values from my own build so you can compare. The local Claude Code agent guide adds a tool-calling stub model, a script agent and a launcher in `kit/`, and a check for the GSA inspection CA file that Node needs. The Microsoft Perception guide adds a `kit/` with a safe four-stage attack simulation for the end-user VM, numbered PowerShell scripts to grant the Recon Agent its permissions, seed endpoint and cloud alerts, show which incident the alerts joined and release an isolated device, a list of twelve things that cost me time, and a 25-minute talk track.

---

## How to use these guides

1. Open the demo's `README.md` and read the **prerequisites** and any **constraints** notes first. They save the most time.
2. Replace every `<PLACEHOLDER>` with your own values. Placeholders are written in angle brackets, for example `<APP_NAME>`.
3. Follow the parts in order and use the verification steps to check each one worked before moving on.
4. Do the setup at least a day before you need to present. Some of these services take hours to propagate.

---

## Good to know

- **These are demos, not production guidance.** They are built to show a control working clearly, not to be a hardened reference design.
- **Several features are in Preview.** Behaviour, names and requirements can change. The Claude Code + Defender guide says when it was last verified and links the Microsoft Learn pages it relies on. Check the product documentation if something behaves differently from the guide.
- **Only use them where you are authorised to test.** Several demos deliberately use strings or traffic that look like attacks.
- **All data is synthetic.** No real customer data is used or needed.
- **No secrets are stored here.** Keys in the samples are placeholders, and tenant names and IDs have been removed.
- **Cost.** Some demos create billable Azure resources, such as VMs. Deallocate or delete them when you finish.

---

## Adding new demos

Each demo gets its own folder named `<topic>-demo/` containing a `README.md` as a complete guide, a `PROMPTS.md` of Scout prompts that build it, and its source files. New demos are added to the table above and to the Scout prompts table. Builds that are about Agent 365 itself go in the [Agent 365 Eval](https://github.com/stscholz914/Agent-365-Eval) repository under `setup/`.

---

## Licence

MIT. See [`LICENSE`](LICENSE). Use, copy and adapt freely. There is no warranty and no official support.

*Last updated 15 December 2026.*
