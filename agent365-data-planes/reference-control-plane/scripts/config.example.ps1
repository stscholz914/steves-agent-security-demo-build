# Copy this file to config.ps1 (it is git-ignored) and replace every <PLACEHOLDER>.
# Use a lab or dev/test tenant. Never commit config.ps1.

$RCP = @{
    TenantId          = '<TENANT_ID>'
    SubscriptionId    = '<SUBSCRIPTION_ID>'
    ResourceGroup     = '<RESOURCE_GROUP>'
    Location          = 'eastus2'

    # Must be globally unique. Lowercase letters and digits, 6 to 50 characters.
    EventHubNamespace = 'evhns-rcp-<UNIQUE>'
    EventHubs         = @('entra-agent-identity', 'agent365-otel-execution', 'defender-agent-security')

    # The viewer's web app name becomes <ViewerApp>.azurewebsites.net, so it must be globally unique.
    ViewerApp         = 'rcp-viewer-<UNIQUE>'
    # If the plan fails with "additional quota" in the resource group region, try another region here.
    ViewerPlanRegion  = 'eastus2'
    ViewerSku         = 'B1'

    # Stage B control plane (database, adapter, API, UI). Both names must be globally unique.
    CoreApp           = 'rcp-core-<UNIQUE>'
    PostgresName      = 'rcp-pg-<UNIQUE>'
    PostgresSku       = 'Standard_B1ms'    # Burstable, about 15 to 20 USD a month
    PostgresRegion    = 'eastus2'          # if you get SkuNotAvailable, try another Region (az postgres flexible-server list-skus does not show subscription restrictions)
    # Stage C plane 2: Log Analytics workspace and Application Insights for the agent's spans (created in the Event Hubs Region).
    WorkspaceName     = 'law-rcp-<UNIQUE>'
    AppInsightsName   = 'appi-rcp-<UNIQUE>'
    # CoreUsers       = @('<USER_UPN_1>')   # optional; defaults to ViewerUsers
    # Auditors        = @('<USER_UPN_1>')   # optional; who may open the access log in the UI (default: every signed-in user)
    # CopilotUsers    = @('<USER_UPN_1>')   # optional: people whose Microsoft 365 Copilot prompts and responses are read (needs a Copilot licence each)
    # DataverseUrl      = 'https://<org>.crm.dynamics.com'   # optional: Copilot Studio conversations. The control plane's identity must be an application user there with ONLY the Bot Transcript Viewer role (STAGE-C.md)
    # CopilotStudioBots = @('<AGENT ID (GUID)>')             # the agents whose conversations are read (Copilot Studio: agent settings, Advanced, Metadata); empty reads none
    # StoreContent    = $true               # optional: keep prompts, responses and tool arguments (default: off). A decision for the data owner
    # EstateExclude   = '^(Generated-)\d+$'  # optional: regex of agent names to leave out of the estate and reconciliation (default: none)
    # BrokerToolRules = @(@{ name = 'tool-not-approved'; agentId = '<agent identity id>'; allowedTools = @('tool_a', 'tool_b') })   # drill S3
    # BrokerGsaRules  = @(@{ name = 'gsa-mcp-block'; agentId = '<agent identity id>'; tools = @('export_customer_pii') })           # drill S4
    # KeeperIntervalMinutes = 10            # optional: how often the keeper checks (55-deploy-keeper.ps1)
    # PlanSku = 'B1'; PlanTier = 'Basic'    # optional: the plan the keeper restores
    # EntraSource = 'loganalytics'          # optional: where the Entra plane is read from, 'eventhub' (default) or 'loganalytics' (the Entra logs go to the workspace and the app reads them there; see STAGE-B.md, "An alternative")
    # AppInsightsFile = "$env:USERPROFILE\.rcp\appinsights.txt"   # optional: where 50-deploy-core.ps1 saves the Application Insights connection string. Set a different file per tenant if you build in more than one, or the second build overwrites the first's
    # JoinTarget      = 0.95                # optional: share of scripted transactions that must join in each plane for the Stage D gate
    # CoreSkipSources = 'NetworkAccessTrafficLogs'  # optional: export categories the control plane should not store

    # Users allowed to open the viewer (user principal names).
    ViewerUsers       = @('<USER_UPN_1>')

    # Action broker (containment loop) (the write side). A separate web app, so the viewer stays read-only.
    BrokerApp         = 'rcp-broker-<UNIQUE>'
    # Users who can open the broker. They are also its approvers.
    BrokerUsers       = @('<USER_UPN_1>', '<USER_UPN_2>')
    # Regex on display names. The broker refuses any agent or package that does not match, so keep it narrow.
    BrokerScope       = '^<AGENT_NAME_PREFIX>'
    # The one agent identity a Defender prompt-injection alert proposes to disable. Must match exactly one agent in scope.
    BrokerSignalTarget = '^<AGENT_NAME_PREFIX>-<AGENT>'

    # Regex for the agents you want the Purview feed and the registry tile to keep. Use '.' for everything.
    AgentPatterns     = @('<AGENT_ID_OR_NAME_PATTERN>', 'Agent365', 'Copilot ?Studio')
    # Strings to mask in every viewer response (tenant name, subscription, namespace and so on).
    MaskPatterns      = @(
        @{ pattern = '<TENANT_ID>';       replacement = '<tenant-id>' },
        @{ pattern = '<SUBSCRIPTION_ID>'; replacement = '<subscription-id>' }
    )

    # Where the optional probe app's secret file is written. Keep it OUTSIDE this repo and any synced folder.
    ProbeSecretFile   = "$env:USERPROFILE\.rcp\probe.json"
}
