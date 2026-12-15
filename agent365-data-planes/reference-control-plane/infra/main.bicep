// Reference Control Plane landing zone (Stages B and C).
//  - PostgreSQL Flexible Server (Burstable B1ms): Microsoft Entra sign-in only, password sign-in disabled. No stored secret.
//  - A consumer group on the Entra hub, so the adapter never competes with the read-only viewer.
//  - A web app (API, UI and the Entra adapter) on the EXISTING App Service plan, with a system-assigned managed identity
//    that holds Azure Event Hubs Data Receiver on the Entra hub only.
// The database role for the web app's identity and the schema are created by init-db.py (a Bicep deployment cannot do that).

param location string
// The database can live in a different Region than the web app: Burstable SKUs are restricted in some Regions per subscription.
param postgresLocation string = location
param postgresName string
param entraAdminObjectId string
param entraAdminName string
param appName string
param planName string
param ehNamespaceName string
param entraHubName string = 'entra-agent-identity'
param securityHubName string = 'defender-agent-security'
param executionHubName string = 'agent365-otel-execution'
// The Region of the Event Hubs namespace: a Log Analytics data export can only reach a namespace in its own Region.
param observabilityLocation string
param workspaceName string
param appInsightsName string
// Which plane adapters the web app starts, and the pattern that scopes the tenant-wide Purview audit feed to your agents.
param planes string = 'entra,security,compliance,inventory,execution'
param agentRegex string = 'Agent365'
param consumerGroupName string = 'rcp-adapter'
param tenantIdValue string = tenant().tenantId
param postgresSku string = 'Standard_B1ms'
param masksJson string = '[]'
// Entra export categories to leave out of the store, comma separated (for example NetworkAccessTrafficLogs).
param skipSources string = ''
// Who may open the access log in the UI (comma-separated user names or object ids). Empty means any signed-in user.
param auditors string = ''
// Keep what people typed (prompts, responses, tool arguments) in the stores. Off by default: a decision for the data owner.
param storeContent string = 'false'
// People whose Microsoft 365 Copilot prompts and responses are read (user principal names or object ids, comma separated). Empty: none.
param copilotUsers string = ''
// Copilot Studio conversations: the Dataverse environment URL and the IDs (GUIDs, comma separated) of the agents to read. Both empty: none.
param dataverseUrl string = ''
param copilotStudioBots string = ''
// Names to leave out of the estate and the reconciliation (a regex), for generated agents in a shared test tenant.
param estateExclude string = ''
// The share of scripted transactions that must join in each plane for the Stage D gate (0 to 1).
param joinTarget string = '0.95'
// Where the Entra plane is read from: 'eventhub' (the Entra diagnostic setting writes to the Entra hub) or 'loganalytics' (it writes to this
// template's workspace and the app reads the Entra tables from there). The default is the hub; see STAGE-B.md, "An alternative".
param entraSource string = 'eventhub'

var dbName = 'rcp'
var eventHubsDataReceiver = 'a638d3c7-ab3a-418d-83e6-5f17a39d4fde'
var logAnalyticsReader = '73c42c96-874c-492b-b04d-ab87d138a893'

resource ns 'Microsoft.EventHub/namespaces@2024-01-01' existing = {
  name: ehNamespaceName
}

resource hub 'Microsoft.EventHub/namespaces/eventhubs@2024-01-01' existing = {
  parent: ns
  name: entraHubName
}

resource group 'Microsoft.EventHub/namespaces/eventhubs/consumergroups@2024-01-01' = {
  parent: hub
  name: consumerGroupName
}

resource securityHub 'Microsoft.EventHub/namespaces/eventhubs@2024-01-01' existing = {
  parent: ns
  name: securityHubName
}

resource securityGroup 'Microsoft.EventHub/namespaces/eventhubs/consumergroups@2024-01-01' = {
  parent: securityHub
  name: consumerGroupName
}

resource executionHub 'Microsoft.EventHub/namespaces/eventhubs@2024-01-01' existing = {
  parent: ns
  name: executionHubName
}

resource executionGroup 'Microsoft.EventHub/namespaces/eventhubs/consumergroups@2024-01-01' = {
  parent: executionHub
  name: consumerGroupName
}

// Plane 2: the agent's OpenTelemetry spans go to Application Insights, which stores them in a Log Analytics workspace.
// A data export rule streams the span tables to the execution hub. The workspace must be in the Event Hubs namespace's Region.
resource workspace 'Microsoft.OperationalInsights/workspaces@2023-09-01' = {
  name: workspaceName
  location: observabilityLocation
  properties: {
    sku: {
      name: 'PerGB2018'
    }
    retentionInDays: 30
  }
}

resource appInsights 'Microsoft.Insights/components@2020-02-02' = {
  name: appInsightsName
  location: observabilityLocation
  kind: 'web'
  properties: {
    Application_Type: 'web'
    WorkspaceResourceId: workspace.id
  }
}

resource spanExport 'Microsoft.OperationalInsights/workspaces/dataExports@2023-09-01' = {
  parent: workspace
  name: 'rcp-spans-to-eventhub'
  properties: {
    destination: {
      resourceId: ns.id
      metaData: {
        eventHubName: executionHubName
      }
    }
    tableNames: [
      'AppDependencies'
      'AppRequests'
      'AppTraces'
      'AppExceptions'
    ]
    enable: true
  }
}

resource pg 'Microsoft.DBforPostgreSQL/flexibleServers@2024-08-01' = {
  name: postgresName
  location: postgresLocation
  sku: {
    name: postgresSku
    tier: 'Burstable'
  }
  properties: {
    version: '16'
    storage: {
      storageSizeGB: 32
    }
    backup: {
      backupRetentionDays: 7
      geoRedundantBackup: 'Disabled'
    }
    highAvailability: {
      mode: 'Disabled'
    }
    authConfig: {
      activeDirectoryAuth: 'Enabled'
      passwordAuth: 'Disabled'
      tenantId: tenantIdValue
    }
    network: {
      publicNetworkAccess: 'Enabled'
    }
  }
}

resource db 'Microsoft.DBforPostgreSQL/flexibleServers/databases@2024-08-01' = {
  parent: pg
  name: dbName
  properties: {
    charset: 'UTF8'
    collation: 'en_US.utf8'
  }
}

// Lets Azure services (the web app) connect. init-db.py adds a temporary rule for the machine that creates the schema.
resource allowAzure 'Microsoft.DBforPostgreSQL/flexibleServers/firewallRules@2024-08-01' = {
  parent: pg
  name: 'AllowAzureServices'
  properties: {
    startIpAddress: '0.0.0.0'
    endIpAddress: '0.0.0.0'
  }
  dependsOn: [db]
}

resource pgAdmin 'Microsoft.DBforPostgreSQL/flexibleServers/administrators@2024-08-01' = {
  parent: pg
  name: entraAdminObjectId
  properties: {
    principalType: 'User'
    principalName: entraAdminName
    tenantId: tenantIdValue
  }
  dependsOn: [allowAzure]
}

resource plan 'Microsoft.Web/serverfarms@2023-12-01' existing = {
  name: planName
}

resource app 'Microsoft.Web/sites@2023-12-01' = {
  name: appName
  location: location
  kind: 'app,linux'
  identity: {
    type: 'SystemAssigned'
  }
  properties: {
    serverFarmId: plan.id
    httpsOnly: true
    siteConfig: {
      linuxFxVersion: 'PYTHON|3.12'
      appCommandLine: 'python -m uvicorn ui.app:app --host 0.0.0.0 --port 8000'
      alwaysOn: true
      ftpsState: 'Disabled'
      minTlsVersion: '1.2'
      appSettings: [
        { name: 'PGHOST', value: pg.properties.fullyQualifiedDomainName }
        { name: 'PGDATABASE', value: dbName }
        { name: 'PGUSER', value: appName }
        { name: 'RCP_TENANT_ID', value: tenantIdValue }
        { name: 'EH_NAMESPACE', value: '${ehNamespaceName}.servicebus.windows.net' }
        { name: 'EH_ENTRA_HUB', value: entraHubName }
        { name: 'EH_CONSUMER_GROUP', value: consumerGroupName }
        { name: 'EH_SECURITY_HUB', value: securityHubName }
        { name: 'EH_EXECUTION_HUB', value: executionHubName }
        { name: 'RCP_PLANES', value: planes }
        { name: 'RCP_ENTRA_SOURCE', value: entraSource }
        { name: 'RCP_ENTRA_WORKSPACE_ID', value: entraSource == 'loganalytics' ? workspace.properties.customerId : '' }
        { name: 'RCP_AGENT_REGEX', value: agentRegex }
        { name: 'RCP_MASKS', value: masksJson }
        { name: 'RCP_SKIP_SOURCES', value: skipSources }
        { name: 'RCP_AUDITORS', value: auditors }
        { name: 'RCP_STORE_CONTENT', value: storeContent }
        { name: 'RCP_COPILOT_USERS', value: copilotUsers }
        { name: 'RCP_DATAVERSE_URL', value: dataverseUrl }
        { name: 'RCP_COPILOT_STUDIO_BOTS', value: copilotStudioBots }
        { name: 'RCP_ESTATE_EXCLUDE', value: estateExclude }
        { name: 'RCP_JOIN_TARGET', value: joinTarget }
        { name: 'SCM_DO_BUILD_DURING_DEPLOYMENT', value: 'true' }
        { name: 'WEBSITES_PORT', value: '8000' }
      ]
    }
  }
}

// Access logging: the platform's own logs go to the Log Analytics workspace, next to the access_log table the app writes.
// Database sign-ins, disconnects and the pgaudit trail (see 50-deploy-core.ps1 and init-db.py), and the web app's requests and
// deployment-site sign-ins.
resource pgLogs 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = {
  scope: pg
  name: 'rcp-access-logs'
  properties: {
    workspaceId: workspace.id
    logAnalyticsDestinationType: 'Dedicated'
    logs: [
      { category: 'PostgreSQLLogs', enabled: true }
      { category: 'PostgreSQLFlexSessions', enabled: true }
    ]
  }
}

resource appLogs 'Microsoft.Insights/diagnosticSettings@2021-05-01-preview' = {
  scope: app
  name: 'rcp-access-logs'
  properties: {
    workspaceId: workspace.id
    logs: [
      { category: 'AppServiceHTTPLogs', enabled: true }
      { category: 'AppServiceAuditLogs', enabled: true }
      { category: 'AppServiceIPSecAuditLogs', enabled: true }
    ]
  }
}

resource receiver 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: hub
  name: guid(hub.id, app.id, eventHubsDataReceiver)
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', eventHubsDataReceiver)
    principalId: app.identity.principalId
    principalType: 'ServicePrincipal'
  }
}

resource receiverSecurity 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: securityHub
  name: guid(securityHub.id, app.id, eventHubsDataReceiver)
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', eventHubsDataReceiver)
    principalId: app.identity.principalId
    principalType: 'ServicePrincipal'
  }
}

resource receiverExecution 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  scope: executionHub
  name: guid(executionHub.id, app.id, eventHubsDataReceiver)
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', eventHubsDataReceiver)
    principalId: app.identity.principalId
    principalType: 'ServicePrincipal'
  }
}

// The Log Analytics route for Entra: the app reads the Entra tables of the workspace (adapters/entra/loganalytics.py). Read-only, on this workspace only.
resource workspaceReader 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (entraSource == 'loganalytics') {
  scope: workspace
  name: guid(workspace.id, app.id, logAnalyticsReader)
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', logAnalyticsReader)
    principalId: app.identity.principalId
    principalType: 'ServicePrincipal'
  }
}

output appInsightsConnectionString string = appInsights.properties.ConnectionString
output workspaceResourceId string = workspace.id
output appHost string = app.properties.defaultHostName
output appPrincipalId string = app.identity.principalId
output postgresHost string = pg.properties.fullyQualifiedDomainName
