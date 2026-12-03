# House Management - local HTTPS sidecar for live phone camera scanning.
# Browsers only allow getUserMedia (live camera) on https:// pages, so this
# process serves the same app on port 8443 with a certificate signed by a local
# CA. Install certs/local-ca.crt on the phone once, then open:
#     https://<this-PC-LAN-IP>:8443
# Keep the main app on port 8000 running for the scheduled jobs.
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$backend = Join-Path $root "backend"
$certs = Join-Path $root "certs"
$port = 8443

$listener = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue
if ($listener) {
    throw "Port $port is already in use. Stop the old HTTPS process first."
}

$uv = Get-Command uv -ErrorAction SilentlyContinue
if (-not $uv -and -not (Test-Path (Join-Path $backend ".venv\Scripts\python.exe"))) {
    throw "uv is not installed and backend\.venv is missing. Install uv or repair the virtual environment."
}

Push-Location $backend
try {
    $env:PYTHONPATH = "."
    if ($uv) {
        uv run --python 3.12 --with-requirements requirements.txt --no-project python scripts/make_local_cert.py
    } else {
        & ".\.venv\Scripts\python.exe" scripts\make_local_cert.py
    }

    # If the main HTTP server is running, it owns the scheduled Telegram report
    # and log-retention jobs. Otherwise this HTTPS process takes them over.
    $main = Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue
    $env:BACKGROUND_JOBS_ENABLED = if ($main) { "false" } else { "true" }

    $lanIp = (Get-NetIPConfiguration | Where-Object { $_.IPv4DefaultGateway } |
        Select-Object -First 1).IPv4Address.IPAddress
    if (-not $lanIp) { $lanIp = "<this-PC-IP>" }

    $firewallRule = Get-NetFirewallRule -DisplayName "House Management POS HTTPS 8443" `
        -ErrorAction SilentlyContinue
    if (-not $firewallRule) {
        Write-Host "Windows Firewall: if the phone cannot connect, run this once in an elevated PowerShell:" -ForegroundColor Yellow
        Write-Host '  New-NetFirewallRule -DisplayName "House Management POS HTTPS 8443" -Direction Inbound -Protocol TCP -LocalPort 8443 -Action Allow -Profile Private'
    }

    Write-Host ""
    Write-Host "==> Live camera HTTPS: https://${lanIp}:$port"
    Write-Host "    CA certificate: $certs\local-ca.crt"
    Write-Host "    On the phone, install it once from http://${lanIp}:8000/ca.crt"
    Write-Host "    Press Ctrl+C to stop HTTPS." -ForegroundColor Yellow

    if ($uv) {
        uv run --python 3.12 --with-requirements requirements.txt --no-project python -m uvicorn app.main:app `
            --host 0.0.0.0 --port $port `
            --ssl-keyfile ..\certs\server.key --ssl-certfile ..\certs\server.crt
    } else {
        & ".\.venv\Scripts\python.exe" -m uvicorn app.main:app `
            --host 0.0.0.0 --port $port `
            --ssl-keyfile ..\certs\server.key --ssl-certfile ..\certs\server.crt
    }
} finally {
    Pop-Location
}
