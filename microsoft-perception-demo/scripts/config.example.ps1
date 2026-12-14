# Copy this file to config.ps1 and fill in your own lab values. config.ps1 is git-ignored.
# Use a lab or dev/test tenant. Never commit config.ps1.

$PCP = @{
    TenantId        = '<TENANT_ID>'
    SubscriptionId  = '<SUBSCRIPTION_ID>'

    # The Windows VM that plays the end-user device. It must be Entra joined and onboarded to Defender for Endpoint.
    VmResourceGroup = '<VM_RESOURCE_GROUP>'
    VmName          = '<VM_NAME>'

    # The Defender for Cloud sample-alert API accepts centralus or westeurope.
    DefenderLocation = 'centralus'
    # Bundles accepted by the simulate API. Trim the list if you only want some services.
    SampleAlertBundles = @('AppServices', 'KeyVaults', 'StorageAccounts', 'VirtualMachines', 'Dns', 'ResourceManager',
                           'CosmosDbs', 'SqlServers', 'Containers', 'KubernetesService')

    # Object ID of the Recon Agent's agent identity: Defender portal > Perception > Agents > Recon Agent > Identity > Agent ID.
    ReconAgentObjectId = '<RECON_AGENT_OBJECT_ID>'
    # Subscriptions the Recon Agent may read (read-only roles are assigned at subscription scope).
    ReconSubscriptionIds = @('<SUBSCRIPTION_ID>')
}
