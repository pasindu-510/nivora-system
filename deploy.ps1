# One-command production deploy (backend + frontend) to cPanel (nivora.lk).
#
#   powershell -ExecutionPolicy Bypass -File .\deploy.ps1
#   ... -SkipTests       skip the backend test suite
#   ... -BackendOnly     don't build/upload the frontend
#
# Steps: checks -> backend tests -> frontend build + zip -> git push ->
# scp the zip -> ssh: pull + deploy-backend.sh (pip, migrate, collectstatic,
# install the zip into the SPA web root, restart, health check) -> health check.
#
# SSH: port 1243, key ~\.ssh\nivora_deploy (its .pub must be imported and
# authorized in cPanel -> Security -> SSH Access).
param([switch]$SkipTests, [switch]$BackendOnly)
$ErrorActionPreference = 'Stop'
$root = $PSScriptRoot
$py = "$root\backend\.venv\Scripts\python.exe"
$zip = "$root\deploy\frontend-dist.zip"
$target = 'nivoralk@nivora.lk'
$key = "$HOME\.ssh\nivora_deploy"
$sshOpts = @('-i', $key, '-o', 'IdentitiesOnly=yes', '-o', 'StrictHostKeyChecking=accept-new', '-o', 'ConnectTimeout=20')

function Step($msg) { Write-Host "`n==> $msg" -ForegroundColor Cyan }
function Fail($msg) { Write-Host "`n$msg" -ForegroundColor Red; exit 1 }
function Run($exe, [string[]]$argv) {
    & $exe @argv
    if ($LASTEXITCODE -ne 0) { Fail "Failed: $exe $($argv -join ' ')" }
}
function Ssh([string]$cmd) { Run 'ssh.exe' ($sshOpts + @('-p', '1243', $target, $cmd)) }

if (-not (Test-Path $key)) { Fail "Missing SSH key $key." }
Set-Location $root

Step 'Checking the SSH connection'
Ssh 'echo connected to $(hostname)'

Step 'Checking the git working tree'
$branch = (git rev-parse --abbrev-ref HEAD).Trim()
if ($branch -ne 'main') { Fail "On branch '$branch' - switch to main first." }
$dirty = @(git status --porcelain --untracked-files=no)
$dirtyCode = @($dirty | Where-Object { $_ -match '^.. (backend|frontend)/' -or $_ -match '^.. (deploy-backend\.sh|\.cpanel\.yml)$' })
if ($dirtyCode) { Fail "Uncommitted code changes (commit them first):`n$($dirtyCode -join "`n")" }
if ($dirty) { Write-Host "Not deployed (uncommitted, not code):`n$($dirty -join "`n")" -ForegroundColor Yellow }

if (-not $SkipTests) {
    Step 'Running backend tests'
    Push-Location backend; Run $py @('manage.py', 'test', 'core'); Pop-Location
}

if (-not $BackendOnly) {
    Step 'Building the frontend'
    Push-Location frontend; Run 'npm.cmd' @('run', 'build'); Pop-Location
    Step 'Zipping frontend\dist'
    New-Item -ItemType Directory -Force "$root\deploy" | Out-Null
    # Python zipfile: forward-slash paths (Compress-Archive's backslashes break on Linux).
    $zipPy = Join-Path $env:TEMP 'nivora-zip-dist.py'
    Set-Content -Encoding ascii $zipPy @'
import os, sys, zipfile
src, out = sys.argv[1], sys.argv[2]
with zipfile.ZipFile(out, 'w', zipfile.ZIP_DEFLATED) as z:
    for d, _, files in os.walk(src):
        for f in files:
            p = os.path.join(d, f)
            z.write(p, os.path.relpath(p, src).replace(os.sep, '/'))
'@
    Run $py @($zipPy, "$root\frontend\dist", $zip)
    Remove-Item $zipPy
}

Step 'Pushing main to GitHub'
Run 'git' @('push', 'origin', 'main')

if (-not $BackendOnly) {
    Step 'Uploading the frontend zip'
    # deploy-backend.sh installs ~/nivora-frontend-dist.zip and then deletes it.
    Run 'scp.exe' ($sshOpts + @('-P', '1243', $zip, "${target}:nivora-frontend-dist.zip"))
}

Step 'Deploying on the server'
# Pull before running the script so the newest deploy-backend.sh is the one that runs.
Ssh ('cd ~/repositories/nivora-system && ' +
     '{ git diff --quiet && git diff --cached --quiet || git stash push -m auto-stash-by-deploy.ps1-$(date +%F_%T); } && ' +
     'git pull --ff-only && bash deploy-backend.sh')

Step 'Health check'
foreach ($u in 'https://api.nivora.lk/api/health/', 'https://system.nivora.lk/') {
    $code = & curl.exe -s -o NUL -w '%{http_code}' --max-time 20 $u
    if ($code -ne '200') { Fail "$u answered $code." }
    Write-Host "$u OK"
}
Write-Host "`nDeploy finished OK." -ForegroundColor Green
