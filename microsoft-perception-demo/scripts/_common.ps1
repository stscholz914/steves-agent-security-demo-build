# Shared helpers. Dot-source this from the numbered scripts. Not meant to be run on its own.

$ErrorActionPreference = 'Stop'

$configPath = Join-Path $PSScriptRoot 'config.ps1'
if (-not (Test-Path $configPath)) { throw 'Create scripts\config.ps1 from config.example.ps1 first.' }
. $configPath

function Invoke-Az {
    # Runs az, fails on a non-zero exit code, returns the text output.
    $prev = $ErrorActionPreference; $ErrorActionPreference = 'Continue'   # az writes warnings to stderr
    try { $out = & az @args 2>&1 } finally { $ErrorActionPreference = $prev }
    if ($LASTEXITCODE -ne 0) { throw "az $($args -join ' ') failed:`n$out" }
    return ($out | Where-Object { "$_" -notmatch '^WARNING' }) -join "`n"
}

function Set-PcpSubscription {
    Invoke-Az account set --subscription $PCP.SubscriptionId | Out-Null
    $tenant = (Invoke-Az account show --query tenantId -o tsv).Trim()
    if ($tenant -ne $PCP.TenantId) { throw "Signed in to tenant $tenant but config says $($PCP.TenantId). Run: az login --tenant $($PCP.TenantId)" }
}

function Invoke-VmScript {
    # Runs a PowerShell script on the demo VM with az vm run-command (as SYSTEM) and returns its output.
    # The script text is written to a temp file because long inline scripts are mangled by shell quoting.
    param([Parameter(Mandatory)][string]$ScriptText)
    $tmp = Join-Path $env:TEMP ("pcp-" + [guid]::NewGuid().ToString('N') + '.ps1')
    Set-Content -Path $tmp -Value $ScriptText -Encoding UTF8
    try {
        Invoke-Az vm run-command invoke --subscription $PCP.SubscriptionId -g $PCP.VmResourceGroup -n $PCP.VmName `
            --command-id RunPowerShellScript --scripts "@$tmp" --query 'value[0].message' -o tsv
    } finally { Remove-Item $tmp -Force -ErrorAction SilentlyContinue }
}

function Get-DefenderApiToken {
    # Token for the Defender for Endpoint API (read, plus unisolate if your role allows it).
    (Invoke-Az account get-access-token --resource https://api.securitycenter.microsoft.com --query accessToken -o tsv).Trim()
}
