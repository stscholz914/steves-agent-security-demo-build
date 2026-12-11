// Keeper: a small Logic App that puts the control plane back when something outside it switches it off.
//
// Some lab and demo subscriptions run an automatic shutdown: it stopped the PostgreSQL server at 00:07 and, half an hour later,
// dropped the App Service plan from Basic to Free (which turns Always On off for the apps on it). The adapters resume from their
// stored position, so nothing is lost while it is off, but the control plane is down until someone puts it back, and the next
// deployment fails on a Free plan. The keeper checks every few minutes and repairs only what has drifted:
//   - the PostgreSQL server is Stopped          -> start it
//   - the App Service plan is not the wanted SKU -> set it back
//   - an app has Always On off                   -> turn it on (the adapters run inside the web app)
//   - an app is Stopped                          -> start it
// It uses its own managed identity with Contributor on the resource group only. It costs a few cents a month (about 4 actions
// per run, every 10 minutes). Each repair shows in the Logic App's run history, so you can see when the shutdown happened.
// Deploy with scripts\55-deploy-keeper.ps1.

param location string = resourceGroup().location
param keeperName string = 'rcp-keeper'
param postgresName string
param planName string
@description('Web apps that must stay running with Always On.')
param siteNames array
param planSku string = 'B1'
param planTier string = 'Basic'
@description('Minutes between checks.')
@minValue(5)
param intervalMinutes int = 10

var armBase = environment().resourceManager
var contributorRoleId = 'b24988ac-6180-42a0-ab88-20f7382dd24c'
var pgId = resourceId('Microsoft.DBforPostgreSQL/flexibleServers', postgresName)
var planId = resourceId('Microsoft.Web/serverfarms', planName)
var auth = {
  type: 'ManagedServiceIdentity'
  audience: armBase
}

resource keeper 'Microsoft.Logic/workflows@2019-05-01' = {
  name: keeperName
  location: location
  identity: { type: 'SystemAssigned' }
  properties: {
    state: 'Enabled'
    definition: {
      '$schema': 'https://schema.management.azure.com/providers/Microsoft.Logic/schemas/2016-06-01/workflowdefinition.json#'
      contentVersion: '1.0.0.0'
      triggers: {
        Every_few_minutes: {
          type: 'Recurrence'
          recurrence: { frequency: 'Minute', interval: intervalMinutes }
        }
      }
      actions: {
        Database: {
          type: 'Scope'
          runAfter: {}
          actions: {
            Get_database: {
              type: 'Http'
              runAfter: {}
              inputs: { method: 'GET', uri: '${armBase}${pgId}?api-version=2024-08-01', authentication: auth }
            }
            If_database_stopped: {
              type: 'If'
              runAfter: { Get_database: ['Succeeded'] }
              expression: { and: [ { equals: [ '@body(\'Get_database\')?[\'properties\']?[\'state\']', 'Stopped' ] } ] }
              actions: {
                Start_database: {
                  type: 'Http'
                  runAfter: {}
                  inputs: { method: 'POST', uri: '${armBase}${pgId}/start?api-version=2024-08-01', authentication: auth }
                }
              }
            }
          }
        }
        Plan: {
          type: 'Scope'
          runAfter: { Database: [ 'Succeeded', 'Failed', 'TimedOut' ] }
          actions: {
            Get_plan: {
              type: 'Http'
              runAfter: {}
              inputs: { method: 'GET', uri: '${armBase}${planId}?api-version=2023-01-01', authentication: auth }
            }
            If_plan_changed: {
              type: 'If'
              runAfter: { Get_plan: ['Succeeded'] }
              expression: { and: [ { not: { equals: [ '@body(\'Get_plan\')?[\'sku\']?[\'name\']', planSku ] } } ] }
              actions: {
                Restore_plan: {
                  type: 'Http'
                  runAfter: {}
                  inputs: {
                    method: 'PATCH'
                    uri: '${armBase}${planId}?api-version=2023-01-01'
                    authentication: auth
                    headers: { 'Content-Type': 'application/json' }
                    body: { sku: { name: planSku, tier: planTier, size: planSku, capacity: 1 } }
                  }
                }
              }
            }
          }
        }
        Apps: {
          type: 'Foreach'
          runAfter: { Plan: [ 'Succeeded', 'Failed', 'TimedOut' ] }
          foreach: siteNames
          runtimeConfiguration: { concurrency: { repetitions: 1 } }
          actions: {
            Get_app_config: {
              type: 'Http'
              runAfter: {}
              inputs: { method: 'GET', uri: '${armBase}${resourceGroup().id}/providers/Microsoft.Web/sites/@{item()}/config/web?api-version=2023-01-01', authentication: auth }
            }
            If_always_on_off: {
              type: 'If'
              runAfter: { Get_app_config: [ 'Succeeded' ] }
              expression: { and: [ { not: { equals: [ '@body(\'Get_app_config\')?[\'properties\']?[\'alwaysOn\']', true ] } } ] }
              actions: {
                Turn_always_on: {
                  type: 'Http'
                  runAfter: {}
                  inputs: {
                    method: 'PATCH'
                    uri: '${armBase}${resourceGroup().id}/providers/Microsoft.Web/sites/@{item()}/config/web?api-version=2023-01-01'
                    authentication: auth
                    headers: { 'Content-Type': 'application/json' }
                    body: { properties: { alwaysOn: true } }
                  }
                }
              }
            }
            Get_app: {
              type: 'Http'
              runAfter: { If_always_on_off: [ 'Succeeded', 'Failed', 'TimedOut' ] }
              inputs: { method: 'GET', uri: '${armBase}${resourceGroup().id}/providers/Microsoft.Web/sites/@{item()}?api-version=2023-01-01', authentication: auth }
            }
            If_app_stopped: {
              type: 'If'
              runAfter: { Get_app: [ 'Succeeded' ] }
              expression: { and: [ { equals: [ '@body(\'Get_app\')?[\'properties\']?[\'state\']', 'Stopped' ] } ] }
              actions: {
                Start_app: {
                  type: 'Http'
                  runAfter: {}
                  inputs: { method: 'POST', uri: '${armBase}${resourceGroup().id}/providers/Microsoft.Web/sites/@{item()}/start?api-version=2023-01-01', authentication: auth }
                }
              }
            }
          }
        }
      }
    }
  }
}

resource contributor 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(resourceGroup().id, keeper.name, contributorRoleId)
  properties: {
    principalId: keeper.identity.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', contributorRoleId)
  }
}

output keeperName string = keeper.name
output principalId string = keeper.identity.principalId
