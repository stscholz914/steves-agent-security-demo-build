# Build it with Scout: copy-paste prompts

Read-only prompts for checking the five Agent 365 data planes in [`README.md`](README.md) against **your own** dev/test tenant. None of them changes anything. To build the landing zone and viewer that receive the data, use the Reference Control Plane's prompts in the separate, private [`Agent-365-Eval`](https://github.com/stscholz914/Agent-365-Eval/blob/main/reference-control-plane/PROMPTS.md) repo.

> **Rules:** dev/test tenant only. Read-only. Show real command output. Mark anything you cannot confirm as "Open".

## Context block

```text
I want to check how the five Agent 365 data planes look in my dev/test tenant <TENANT_ID>, using agent365-data-planes\README.md. Do
read-only checks only: do not create, change or delete anything and do not edit existing diagnostic settings. Show the commands you
run and the evidence. For anything you cannot confirm, write "Open" and say why. Acknowledge, then wait.
```

## Prompts

### Licenses and enablement

```text
Which Agent 365 related licenses (Agent 365, audit for agents, Conditional Access and ID Protection for agents, Defender for AI,
Purview) does the tenant hold, how many seats are used, and who holds them? Is Agent 365 enabled? Table with a "so what" column.
```

### Existing exports

```text
List the existing Entra diagnostic settings, their categories and destinations, whether any sends to an Event Hub, and whether the
RiskyAgents and AgentRiskEvents categories are on. List the Event Hubs namespaces and who owns them. Do not edit anything.
```

### Agents already present

```text
Count the Entra agent identities and agent blueprints (names and counts only), group them by platform where you can tell, and say who
the sponsor is for each group. Which of them would be in scope for an evaluation, and which are samples that I should leave out?
```

### Registry API reachability

```text
Try the agent registry and agent identity Graph endpoints in the guide with the token available to you, and report the HTTP status of
each. If a call needs an application role I do not have, name the role and stop. Do not retry a failing call more than three times.
```

## Tip

Write each finding in the same shape as the guide's "What a real tenant showed" table, so results are comparable across tenants.
