// Optional cloud deployment of Bargainnotificator on Azure, without a Kubernetes cluster to pay for.
// Each service is here for one job, and all of them are cheap at this scale:
//   Container Apps (Consumption)   runs the bot: one container, 0.25 vCPU / 0.5 GiB, restarted when /healthz fails
//   Container Registry (Basic)     private image, built in Azure (az acr build), pulled with a managed identity
//   Key Vault                      config.ini (Discord webhook, eBay keys) as a secret, mounted as a file
//   Storage account (Azure Files)  /data: seen offers and the learned price history survive restarts and redeploys
//   Log Analytics                  the bot's console output, capped at 0.1 GB a day
//   Monitor alert + budget         e-mail when the bot keeps restarting or the month's cost passes the budget
// No password or key is stored by hand: the app uses a user-assigned managed identity for the registry and Key Vault.
//
// deploy.sh deploys this template twice: first without the app (deployApp=false) to create the registry, then,
// after building the image there, with the app.

@description('Short, globally unique prefix: lowercase letters, digits and dashes, starting with a letter.')
@minLength(3)
@maxLength(20)
param namePrefix string

@description('Azure region. Defaults to the resource group region.')
param location string = resourceGroup().location

@description('Contents of config.ini. Stored only in Key Vault.')
@secure()
param configIni string

@description('false on the first run (the image does not exist yet), true once it is in the registry.')
param deployApp bool = false

@description('Full image name, e.g. <registry>.azurecr.io/bargainnotificator:<tag>. Needed when deployApp is true.')
param image string = ''

@description('E-mail for the restart alert and the budget. Empty = no alert and no budget.')
param alertEmail string = ''

@description('Monthly budget in the billing currency; e-mails at 80% spent and when the forecast passes 100%. 0 = none.')
param monthlyBudget int = 10

@description('First day of the budget period (must be the first of a month). deploy.sh keeps the existing one.')
param budgetStartDate string = utcNow('yyyy-MM-01')

var compactPrefix = toLower(replace(namePrefix, '-', ''))
var roleIds = {
  acrPull: '7f951dda-4ed3-4680-a7ca-43fe172d538d'
  keyVaultSecretsUser: '4633458b-17de-408a-b874-0445c86b69e6'
}

resource identity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: '${namePrefix}-id'
  location: location
}

resource registry 'Microsoft.ContainerRegistry/registries@2023-07-01' = {
  name: '${compactPrefix}registry'
  location: location
  sku: {
    name: 'Basic'
  }
  properties: {
    adminUserEnabled: false
  }
}

resource acrPull 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(registry.id, identity.id, roleIds.acrPull)
  scope: registry
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roleIds.acrPull)
    principalId: identity.properties.principalId
    principalType: 'ServicePrincipal'
  }
}

resource vault 'Microsoft.KeyVault/vaults@2023-07-01' = {
  name: '${namePrefix}-kv'
  location: location
  properties: {
    tenantId: subscription().tenantId
    sku: {
      family: 'A'
      name: 'standard'
    }
    enableRbacAuthorization: true
    softDeleteRetentionInDays: 7
  }
}

resource configSecret 'Microsoft.KeyVault/vaults/secrets@2023-07-01' = {
  parent: vault
  name: 'config-ini'
  properties: {
    value: configIni
    contentType: 'text/plain'
  }
}

resource secretsUser 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(vault.id, identity.id, roleIds.keyVaultSecretsUser)
  scope: vault
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roleIds.keyVaultSecretsUser)
    principalId: identity.properties.principalId
    principalType: 'ServicePrincipal'
  }
}

resource storage 'Microsoft.Storage/storageAccounts@2023-05-01' = {
  name: take('${compactPrefix}data', 24)
  location: location
  kind: 'StorageV2'
  sku: {
    name: 'Standard_LRS'
  }
  properties: {
    minimumTlsVersion: 'TLS1_2'
    allowBlobPublicAccess: false
    supportsHttpsTrafficOnly: true
  }
}

resource fileService 'Microsoft.Storage/storageAccounts/fileServices@2023-05-01' = {
  parent: storage
  name: 'default'
}

resource share 'Microsoft.Storage/storageAccounts/fileServices/shares@2023-05-01' = {
  parent: fileService
  name: 'data'
  properties: {
    shareQuota: 1
  }
}

resource logs 'Microsoft.OperationalInsights/workspaces@2023-09-01' = {
  name: '${namePrefix}-logs'
  location: location
  properties: {
    sku: {
      name: 'PerGB2018'
    }
    retentionInDays: 30
    workspaceCapping: {
      dailyQuotaGb: json('0.1')
    }
  }
}

resource environment 'Microsoft.App/managedEnvironments@2026-07-01' = {
  name: '${namePrefix}-env'
  location: location
  properties: {
    // the mode must be explicit: without it Azure creates an "express" environment, which cannot mount
    // Azure Files. The mode of an existing environment cannot change (deploy.sh deletes an express one).
    // The Consumption profile is billed per use.
    environmentMode: 'WorkloadProfiles'
    workloadProfiles: [
      {
        name: 'Consumption'
        workloadProfileType: 'Consumption'
      }
    ]
    appLogsConfiguration: {
      destination: 'log-analytics'
      logAnalyticsConfiguration: {
        customerId: logs.properties.customerId
        sharedKey: logs.listKeys().primarySharedKey
      }
    }
  }
}

resource environmentStorage 'Microsoft.App/managedEnvironments/storages@2026-07-01' = {
  parent: environment
  name: 'data'
  properties: {
    azureFile: {
      accountName: storage.name
      accountKey: storage.listKeys().keys[0].value
      shareName: share.name
      accessMode: 'ReadWrite'
    }
  }
}

resource app 'Microsoft.App/containerApps@2024-03-01' = if (deployApp) {
  name: '${namePrefix}-bot'
  location: location
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: {
      '${identity.id}': {}
    }
  }
  properties: {
    environmentId: environment.id
    workloadProfileName: 'Consumption'
    configuration: {
      // no ingress: the bot only makes outgoing requests
      activeRevisionsMode: 'Single'
      registries: [
        {
          server: registry.properties.loginServer
          identity: identity.id
        }
      ]
      secrets: [
        {
          // versionless URI: a new secret version reaches the app within 30 minutes (or after a restart)
          name: 'config-ini'
          keyVaultUrl: configSecret.properties.secretUri
          identity: identity.id
        }
      ]
    }
    template: {
      containers: [
        {
          name: 'bot'
          image: image
          resources: {
            cpu: json('0.25')
            memory: '0.5Gi'
          }
          volumeMounts: [
            {
              volumeName: 'data'
              mountPath: '/data'
            }
            {
              volumeName: 'config'
              mountPath: '/config'
            }
          ]
          probes: [
            {
              // /healthz fails when no step has finished for 15 minutes
              type: 'Liveness'
              httpGet: {
                path: '/healthz'
                port: 9100
              }
              initialDelaySeconds: 60
              periodSeconds: 60
              failureThreshold: 3
            }
          ]
        }
      ]
      // exactly one instance: two bots would send every alert twice
      scale: {
        minReplicas: 1
        maxReplicas: 1
      }
      volumes: [
        {
          name: 'data'
          storageType: 'AzureFile'
          storageName: environmentStorage.name
          // the image runs as uid 10001
          mountOptions: 'uid=10001,gid=10001,dir_mode=0750,file_mode=0640'
        }
        {
          name: 'config'
          storageType: 'Secret'
          secrets: [
            {
              secretRef: 'config-ini'
              path: 'config.ini'
            }
          ]
        }
      ]
    }
  }
  dependsOn: [
    acrPull
    secretsUser
  ]
}

resource actionGroup 'Microsoft.Insights/actionGroups@2023-01-01' = if (!empty(alertEmail)) {
  name: '${namePrefix}-alerts'
  location: 'global'
  properties: {
    groupShortName: 'bargainbot'
    enabled: true
    emailReceivers: [
      {
        name: 'owner'
        emailAddress: alertEmail
        useCommonAlertSchema: true
      }
    ]
  }
}

resource restartAlert 'Microsoft.Insights/metricAlerts@2018-03-01' = if (deployApp && !empty(alertEmail)) {
  name: '${namePrefix}-bot-restarting'
  location: 'global'
  properties: {
    description: 'The bot container was restarted: the process crashed or /healthz failed (no step finished for 15 minutes).'
    severity: 2
    enabled: true
    scopes: [
      app.id
    ]
    evaluationFrequency: 'PT15M'
    windowSize: 'PT1H'
    criteria: {
      'odata.type': 'Microsoft.Azure.Monitor.SingleResourceMultipleMetricCriteria'
      allOf: [
        {
          criterionType: 'StaticThresholdCriterion'
          name: 'restarts'
          metricNamespace: 'Microsoft.App/containerApps'
          metricName: 'RestartCount'
          operator: 'GreaterThan'
          threshold: 0
          timeAggregation: 'Maximum'
        }
      ]
    }
    actions: [
      {
        actionGroupId: actionGroup.id
      }
    ]
  }
}

resource budget 'Microsoft.Consumption/budgets@2023-11-01' = if (!empty(alertEmail) && monthlyBudget > 0) {
  name: '${namePrefix}-monthly'
  properties: {
    category: 'Cost'
    amount: monthlyBudget
    timeGrain: 'Monthly'
    timePeriod: {
      startDate: budgetStartDate
    }
    notifications: {
      actual80: {
        enabled: true
        operator: 'GreaterThan'
        threshold: 80
        thresholdType: 'Actual'
        contactEmails: [
          alertEmail
        ]
      }
      forecast100: {
        enabled: true
        operator: 'GreaterThan'
        threshold: 100
        thresholdType: 'Forecasted'
        contactEmails: [
          alertEmail
        ]
      }
    }
  }
}

output registryName string = registry.name
output registryLoginServer string = registry.properties.loginServer
output appName string = '${namePrefix}-bot'
output logsWorkspace string = logs.name
