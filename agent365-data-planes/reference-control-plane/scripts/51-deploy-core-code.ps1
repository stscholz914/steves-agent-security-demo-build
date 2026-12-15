# Fast redeploy of the control plane's code only: zips ui, adapters and schema and deploys them (about 3 minutes). It does not touch the
# infrastructure, the database, the roles or the app settings; use 50-deploy-core.ps1 for those (first time, or after a settings change).

. "$PSScriptRoot\lib.ps1"
Set-RcpSubscription
$rg = $RCP.ResourceGroup
$app = $RCP.CoreApp
$root = Join-Path $PSScriptRoot '..'

$stage = Join-Path ([IO.Path]::GetTempPath()) 'rcp-core-stage'
Remove-Item $stage -Recurse -Force -ErrorAction SilentlyContinue
New-Item -ItemType Directory $stage | Out-Null
Copy-Item (Join-Path $root 'ui') $stage -Recurse
Copy-Item (Join-Path $root 'adapters') $stage -Recurse
Copy-Item (Join-Path $root 'schema') $stage -Recurse
Copy-Item (Join-Path $root 'ui\requirements.txt') (Join-Path $stage 'requirements.txt')
Get-ChildItem $stage -Recurse -Directory -Filter __pycache__ | Remove-Item -Recurse -Force
$zip = Join-Path ([IO.Path]::GetTempPath()) 'rcp-core.zip'
Remove-Item $zip -ErrorAction SilentlyContinue
# Windows PowerShell 5.1 Compress-Archive writes backslash paths that Linux does not unpack into folders, so zip with Python.
& python -c "import os,sys,zipfile; d=sys.argv[1]; z=zipfile.ZipFile(sys.argv[2],'w',zipfile.ZIP_DEFLATED); [z.write(os.path.join(r,f),os.path.relpath(os.path.join(r,f),d).replace(os.sep,'/')) for r,ds,fs in os.walk(d) for f in fs]; z.close()" $stage $zip
if ($LASTEXITCODE -ne 0) { throw 'Could not build the zip' }
try { Invoke-Az webapp deploy -g $rg -n $app --src-path $zip --type zip --async true --track-status false -o none | Out-Null } finally { Remove-Item $zip, $stage -Recurse -Force -ErrorAction SilentlyContinue }
Write-Host "Code deployed to $app. The app restarts and the adapters resume from their stored position (a few minutes)."
