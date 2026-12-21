# Start Price Tracker locally (no Docker): backend API + scheduler and the web app.
# Usage:  .\start.bat            (or: powershell -ExecutionPolicy Bypass -File start.ps1)
#         .\start.bat -Port 3001 -BackendPort 8001 -NoBrowser -Rebuild
# First run sets everything up (Python env, packages, database, web build); later runs start in seconds.
# Press Ctrl+C to stop both servers.
param(
    [int]$Port = 3000,
    [int]$BackendPort = 8000,
    [switch]$NoBrowser,
    [switch]$Rebuild
)

# Native tools write progress to stderr; with "Stop", Windows PowerShell 5.1 would treat that as a failure.
$ErrorActionPreference = "Continue"
$Root = $PSScriptRoot
$Backend = Join-Path $Root "backend"
$Frontend = Join-Path $Root "frontend"
$Venv = Join-Path $Root ".venv"
$VenvPy = Join-Path $Venv "Scripts\python.exe"
$DataDir = Join-Path $Backend "data"

function Say($msg) { Write-Host "==> $msg" -ForegroundColor Cyan }
function Fail($msg) { Write-Host "ERROR: $msg" -ForegroundColor Red; exit 1 }
function Check($what) { if ($LASTEXITCODE -ne 0) { Fail "$what failed (exit code $LASTEXITCODE)." } }

function Test-PortInUse([int]$p) {
    $c = New-Object System.Net.Sockets.TcpClient
    try { $c.Connect("127.0.0.1", $p); return $true } catch { return $false } finally { $c.Close() }
}

function Get-Hash($path) { (Get-FileHash -Algorithm SHA256 $path).Hash }

# ---------------------------------------------------------------- prerequisites
$PyCmd = $null
foreach ($cand in @(@("py", "-3"), @("python"))) {
    if (Get-Command $cand[0] -ErrorAction SilentlyContinue) {
        $args0 = @($cand | Select-Object -Skip 1)
        $ver = & $cand[0] @args0 -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null
        if ($LASTEXITCODE -eq 0 -and $ver -and ([version]$ver -ge [version]"3.11")) { $PyCmd = $cand; break }
    }
}
if (-not (Test-Path $VenvPy) -and -not $PyCmd) { Fail "Python 3.11 or newer is required. Install it from https://www.python.org/downloads/ (tick 'Add to PATH')." }
if (-not (Get-Command node -ErrorAction SilentlyContinue)) { Fail "Node.js is required. Install the LTS version from https://nodejs.org/." }

foreach ($p in @($BackendPort, $Port)) {
    if (Test-PortInUse $p) { Fail "Port $p is already in use. Is the app already running? Close it, or pick other ports: .\start.bat -Port 3001 -BackendPort 8001" }
}

# ---------------------------------------------------------------- backend setup
if (-not (Test-Path $VenvPy)) {
    Say "Creating the Python environment (first run only)"
    $args0 = @($PyCmd | Select-Object -Skip 1)
    & $PyCmd[0] @args0 -m venv $Venv; Check "Creating the Python environment"
}
$req = Join-Path $Backend "requirements.txt"
$reqStamp = Join-Path $Venv ".requirements.sha256"
$reqHash = Get-Hash $req
if (-not (Test-Path $reqStamp) -or (Get-Content $reqStamp -Raw).Trim() -ne $reqHash) {
    Say "Installing backend packages"
    & $VenvPy -m pip install --disable-pip-version-check -q -r $req; Check "Installing backend packages"
    Set-Content -Path $reqStamp -Value $reqHash
}

Say "Updating the database"
New-Item -ItemType Directory -Force -Path $DataDir | Out-Null
Push-Location $Backend
& $VenvPy -m alembic upgrade head; $code = $LASTEXITCODE
Pop-Location
if ($code -ne 0) { Fail "Database migration failed (exit code $code)." }

# ---------------------------------------------------------------- frontend setup
Push-Location $Frontend
try {
    $lock = Join-Path $Frontend "package-lock.json"
    $lockStamp = Join-Path $Frontend "node_modules\.package-lock.sha256"
    $lockHash = Get-Hash $lock
    if (-not (Test-Path $lockStamp) -or (Get-Content $lockStamp -Raw).Trim() -ne $lockHash) {
        Say "Installing web app packages"
        & npm.cmd install --no-audit --no-fund --loglevel=error; Check "Installing web app packages"
        Set-Content -Path $lockStamp -Value (Get-Hash $lock)
    }

    $buildId = Join-Path $Frontend ".next\BUILD_ID"
    $needBuild = $Rebuild -or -not (Test-Path $buildId)
    if (-not $needBuild) {
        $built = (Get-Item $buildId).LastWriteTimeUtc
        $sources = @(Get-ChildItem -Recurse -File (Join-Path $Frontend "src"), (Join-Path $Frontend "public") -ErrorAction SilentlyContinue) +
                   @(Get-ChildItem -File $Frontend | Where-Object { $_.Name -match '^(package\.json|next\.config\..*|tsconfig\.json|postcss\.config\..*)$' })
        $needBuild = [bool]($sources | Where-Object { $_.LastWriteTimeUtc -gt $built } | Select-Object -First 1)
    }
    if ($needBuild) {
        Say "Building the web app (takes a minute, only after code changes)"
        & npm.cmd run build --silent; Check "Building the web app"
    }
} finally { Pop-Location }

# ---------------------------------------------------------------- run
$logOut = Join-Path $DataDir "backend.log"
$logErr = Join-Path $DataDir "backend.err.log"
Say "Starting the backend on port $BackendPort (logs: backend\data\backend*.log)"
$backendProc = Start-Process -FilePath $VenvPy -WorkingDirectory $Backend -NoNewWindow -PassThru `
    -RedirectStandardOutput $logOut -RedirectStandardError $logErr `
    -ArgumentList @("-m", "uvicorn", "app.main:create_app", "--factory", "--host", "127.0.0.1", "--port", "$BackendPort")

$ready = $false
for ($i = 0; $i -lt 60; $i++) {
    if ($backendProc.HasExited) { break }
    try { Invoke-RestMethod "http://127.0.0.1:$BackendPort/api/health" -TimeoutSec 2 | Out-Null; $ready = $true; break } catch { Start-Sleep -Milliseconds 500 }
}
if (-not $ready) {
    if (-not $backendProc.HasExited) { Stop-Process -Id $backendProc.Id -Force }
    Write-Host (Get-Content $logErr -Tail 20 -ErrorAction SilentlyContinue | Out-String)
    Fail "The backend did not start. See backend\data\backend.err.log."
}

$url = "http://localhost:$Port"
Write-Host ""
Write-Host "  Price Tracker is running at $url" -ForegroundColor Green
Write-Host "  Press Ctrl+C to stop." -ForegroundColor Green
Write-Host ""
if (-not $NoBrowser) {
    Start-Job -ScriptBlock { param($u) Start-Sleep -Seconds 3; Start-Process $u } -ArgumentList $url | Out-Null
}

$env:BACKEND_URL = "http://127.0.0.1:$BackendPort"
Push-Location $Frontend
try {
    & npm.cmd exec --no -- next start -p $Port
} finally {
    Pop-Location
    if (-not $backendProc.HasExited) {
        Say "Stopping the backend"
        # uvicorn may have a child process; stop the whole tree.
        & taskkill.exe /PID $backendProc.Id /T /F 2>$null | Out-Null
    }
}
