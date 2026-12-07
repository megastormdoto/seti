param(
    [int]$N = 13,
    [int]$BasePort = 7000,
    [string]$Scheme = "star",
    [string]$BaseDir = "state"
)

$ErrorActionPreference = "Stop"
$root = (Get-Location).Path
$procs = @()

Write-Host "=== Starting $N nodes (scheme: $Scheme) ===" -ForegroundColor Cyan

$states = @(1..$N | ForEach-Object { "$BaseDir$_" })
& python -m src.security.provision trusted-peers.pem @states
if ($LASTEXITCODE -ne 0) { throw "TLS identity provisioning failed" }

for ($i = 1; $i -le $N; $i++) {
    $port = [int]$BasePort + $i
    $stateDir = "$BaseDir$i"

    $bootstrap = ""
    if ($Scheme -eq "star") {
        if ($i -gt 1) { $bootstrap = "127.0.0.1:$([int]$BasePort + 1)" }
    } elseif ($Scheme -eq "ring") {
        if ($i -gt 1) { $bootstrap = "127.0.0.1:$([int]$BasePort + $i - 1)" }
    }

    $envVars = @{
        STATE_DIR = $stateDir
        PORT = "$port"
        TLS_TRUST_BUNDLE = (Join-Path $root "trusted-peers.pem")
    }
    if ($bootstrap) { $envVars["BOOTSTRAP_PEERS"] = $bootstrap }

    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = "python"
    $psi.Arguments = "-m src.main"
    $psi.WorkingDirectory = $root
    $psi.UseShellExecute = $false
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.CreateNoWindow = $true

    foreach ($k in $envVars.Keys) {
        $psi.EnvironmentVariables[$k] = $envVars[$k]
    }

    $proc = [System.Diagnostics.Process]::Start($psi)
    $procs += @{ Proc = $proc; Port = $port; StateDir = $stateDir; Index = $i }
    Write-Host "  Node $i -> :$port, STATE_DIR=$stateDir, bootstrap=$bootstrap"
}

Write-Host "`n=== Waiting for readiness ===" -ForegroundColor Cyan
$timeout = 30
$start = Get-Date
$ready = @{}
while ((Get-Date) - $start -lt [TimeSpan]::FromSeconds($timeout)) {
    $allReady = $true
    foreach ($p in $procs) {
        if ($ready[$p.Port]) { continue }
        try {
            $client = New-Object System.Net.Sockets.TcpClient
            $client.Connect("127.0.0.1", [int]$p.Port)
            $client.Close()
            $ready[$p.Port] = $true
            Write-Host "  Port $($p.Port) ready"
        } catch {
            $allReady = $false
        }
    }
    if ($allReady) { break }
    Start-Sleep -Milliseconds 500
}

if ($ready.Count -lt $N) {
    Write-Host "WARNING: only $($ready.Count)/$N nodes ready" -ForegroundColor Yellow
}

Write-Host "`n=== Waiting for DHT convergence (5 sec) ===" -ForegroundColor Cyan
Start-Sleep -Seconds 5

$pidsFile = "scripts\network_pids.txt"
$procs | ForEach-Object { "$($_.Proc.Id) $($_.Port) $($_.StateDir)" } | Out-File -FilePath $pidsFile -Encoding utf8
Write-Host "`nPIDs saved to $pidsFile" -ForegroundColor Green

Write-Host "`n=== Network started. Press Enter to stop ===" -ForegroundColor Cyan
Read-Host | Out-Null

Write-Host "Stopping nodes..." -ForegroundColor Yellow
foreach ($p in $procs) {
    try {
        if (-not $p.Proc.HasExited) { $p.Proc.Kill() }
    } catch {}
}
Write-Host "Done." -ForegroundColor Green
