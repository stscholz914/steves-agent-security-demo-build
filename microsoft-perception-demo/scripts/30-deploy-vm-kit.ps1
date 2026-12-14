# Copies the kit\ folder to C:\PerceptionDemo on the demo VM and puts two shortcuts on the Public Desktop:
#   "Perception Demo - Run Attack Simulation" and "Perception Demo - Cleanup" (both set to Run as administrator).
# Files are sent inside the run-command script as base64, so the VM needs no internet access or file share.
. "$PSScriptRoot\_common.ps1"
Set-PcpSubscription

$kit = Join-Path $PSScriptRoot '..\kit'
$files = Get-ChildItem $kit -File
$entries = foreach ($f in $files) { "    '$($f.Name)' = '$([Convert]::ToBase64String([IO.File]::ReadAllBytes($f.FullName)))'" }

$installer = @"
`$root = 'C:\PerceptionDemo'
New-Item -ItemType Directory -Force -Path `$root | Out-Null
`$payload = @{
$($entries -join "`n")
}
foreach (`$name in `$payload.Keys) { [IO.File]::WriteAllBytes((Join-Path `$root `$name), [Convert]::FromBase64String(`$payload[`$name])) }

`$wsh = New-Object -ComObject WScript.Shell
foreach (`$pair in @(@('Perception Demo - Run Attack Simulation', 'Run-FullAttackSim.cmd'), @('Perception Demo - Cleanup', 'Run-Cleanup.cmd'))) {
    `$lnk = Join-Path 'C:\Users\Public\Desktop' (`$pair[0] + '.lnk')
    `$s = `$wsh.CreateShortcut(`$lnk)
    `$s.TargetPath = Join-Path `$root `$pair[1]
    `$s.WorkingDirectory = `$root
    `$s.IconLocation = 'shell32.dll,77'
    `$s.Save()
    `$bytes = [IO.File]::ReadAllBytes(`$lnk); `$bytes[0x15] = `$bytes[0x15] -bor 0x20; [IO.File]::WriteAllBytes(`$lnk, `$bytes)   # Run as administrator
}
Get-ChildItem `$root | Select-Object Name, Length | Format-Table -AutoSize | Out-String
"@

Write-Host "Installing $($files.Count) kit files on $($PCP.VmName)..."
Invoke-VmScript $installer
