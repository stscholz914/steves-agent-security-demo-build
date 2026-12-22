# What's new since Ignite 2026 (and what was re-verified here)

Microsoft announced a lot for Agent 365, Entra, Defender and Purview at Ignite 2026 (17 to 20 November) and in the weeks after. This note is a short, practical summary for people using the demos in this repo: what changed, what is now GA versus still Preview, and what was actually re-checked against a real (December 2026) tenant rather than just read from the announcement. If you want the fuller treatment — a step-by-step evaluation guide with pass/fail criteria — see [Guide 07 in my companion eval-build repo](https://github.com/stscholz914/Customer_Eval_Build/blob/main/Eval/Guides/07-Whats-New-Ignite-2026.md).

## Now GA (was Preview when these demos were built)

- **Local agent discovery** in Microsoft Defender (the detection behind the [Claude Code + Defender demo](claude-code-defender-demo/README.md) and the [local agent + MCP firewall demo](claude-codelocal-agent/README.md)) is generally available.
- **Tools Registry** — what the [GSA MCP firewall demo](gsa-mcp-firewall-demo/README.md) calls "Tools Request (Preview)" when registering the demo MCP server — is now generally available and renamed. Same screen, same capability, new name and GA status.
- **AI agent runtime protection** for local agents on Windows (the control the Claude Code + Defender demo shows) is generally available.

## Still Preview, and new since these demos were built

- **Microsoft Entra Agent ID for local agents** (starting with Claude Code and GitHub Copilot CLI): a discovered local agent can now get its own Entra identity, separate from the signed-in user, once Defender has discovered it and it has real interactive activity.
- **Purview DLP for local agents**: a new `Agents (Preview)` location in the DLP policy wizard (**Data Loss Prevention > Policies > Create policy > Enterprise applications & devices > Custom policy**), with flexible scoping to an agent category (today just one: *all local agents running on user devices*) or specific agents by name or ID. This extends the [Purview DLP for Copilot demo](purview-copilot-dlp-demo/README.md) pattern to local agents like Claude Code and GitHub Copilot CLI for the first time.
- **Dynamic agent risk**: one risk level per agent, surfaced in the Microsoft 365 admin center, Defender, Entra and Purview together.
- **Conditional Access dynamic controls for agents**, evaluated at the point of action rather than only at sign-in.
- **Microsoft Execution Containers (MXC)** plus Intune policy for local-agent containment, and Global Secure Access network policies/MCP Firewall rules tailored to agent type and risk (building on the [GSA MCP firewall demo](gsa-mcp-firewall-demo/README.md)'s approach).
- **Entra Agent ID extended to more connected platforms** (Salesforce Agentforce, Amazon AgentCore, Google Vertex AI, Databricks, Snowflake, Anthropic Claude Managed Agents, OpenAI, Oracle, SAP, ServiceNow, UiPath) with secretless authentication, and to Microsoft Autopilot.
- **Agent Map use cases, Action center, Copilot Cowork with the Agent 365 admin plugin, multi-tenant agent management, Agent 365 Business Analytics and Cost Management** — all new, none built in this repo's demos.

## Re-verified against a real tenant (December 2026)

- **49 agent identities already existed** as Entra `servicePrincipalType: ServiceIdentity` objects — Entra Agent ID is on by default once Agent 365 is active, not something you switch on separately.
- **A report-only Conditional Access policy was already present**: `Agents - Block ownerless agent identities`. Nobody in this repo's demos created it; it looks like a Microsoft-provided default.
- **Two Microsoft-provided Purview DLP policies were already present**: `Agent 365 - Prevent Copilot from processing sensitive content` and `Agent 365 - Prevent email of sensitive data`. Check for these before building your own Agent 365-scoped DLP policy, to avoid duplicating coverage.
- **A working example of the new local-agent DLP location was built**: a policy scoped to `Agents (Preview)` / *all local agents running on user devices*, matching on the `All Credential Types` sensitive info type across the `Processing prompts`, `Invoking tool/MCP servers` and `Responding tool/MCP servers` activities, in `Audit only` mode and simulation.
- **AI agent runtime protection prerequisites and enable commands were re-confirmed** on a current Windows 11 24H2 build (`Set-MpPreference -AiAgentProtection Audit` / `-AiAgentNetworkInspection Audit`), matching the [Claude Code + Defender demo](claude-code-defender-demo/README.md) exactly.
- **Resolved: detection works via both channels — the issue was mode and delay, not the channel.** A Run Command (SYSTEM) test and a real interactive-session test both produced a `Suspicious AI prompt injection detected` alert, 3 to 6 minutes and 7 to 8 minutes after the prompt respectively. Neither showed anything on screen, because Audit mode is silent by design (the prompt completes normally; only an informational alert is raised). Switching to Block mode (`Set-MpPreference -AiAgentProtection Block`) and using a fresh terminal produced the expected visible block message immediately. **If a test looks like nothing happened, wait at least 10 minutes and check the Defender portal before concluding the feature isn't working**, and remember Audit mode never shows a popup regardless of channel.

*Checked December 2026. Several features above are Preview: names, locations and behavior can change. Re-check against your own tenant before presenting.*
