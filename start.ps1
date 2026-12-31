# Starts RepoMind in Docker and opens it. Safe to run again at any time.
#   .\start.cmd            the app
#   .\start.cmd -LocalAI   also a local model that writes answers without an account (5 GB download)
param([switch]$LocalAI, [switch]$NoBrowser)
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$model = 'qwen2.5-coder:1.5b'

function Stop-WithMessage($text) { Write-Host "`n$text" -ForegroundColor Red; exit 1 }
function Test-Docker { cmd /c 'docker info >nul 2>&1'; $LASTEXITCODE -eq 0 }

if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    Stop-WithMessage 'Docker is needed. Install Docker Desktop from https://www.docker.com/products/docker-desktop and run this again.'
}
if (-not (Test-Docker)) {
    Write-Host 'Starting Docker Desktop...'
    cmd /c 'docker desktop start >nul 2>&1'
    for ($i = 0; $i -lt 60 -and -not (Test-Docker); $i++) { Start-Sleep 2 }
    if (-not (Test-Docker)) { Stop-WithMessage 'Docker is installed but not running. Open Docker Desktop, wait until it is ready, and run this again.' }
}

if (-not (Test-Path .env)) {
    if ((docker volume ls -q --filter 'name=^repomind_postgres_data$')) {
        Stop-WithMessage 'A RepoMind database exists, but its .env file with the password is missing. Restore .env and run this again.'
    }
    $password = -join ((1..2) | ForEach-Object { [guid]::NewGuid().ToString('N') })
    $text = (Get-Content .env.example -Raw) -replace 'change-me', $password
    [IO.File]::WriteAllText("$PSScriptRoot\.env", $text)
    Write-Host 'Created .env with a random database password.'
}

$profiles = @('--profile', 'full')
if ($LocalAI) { $profiles += '--profile', 'local-ai' }
Write-Host 'Starting RepoMind. The first start takes several minutes.'
docker compose --profile full build
if ($LASTEXITCODE) {
    if (-not (docker images -q repomind-app)) { Stop-WithMessage 'RepoMind could not be built. Check the internet connection and run this again.' }
    $stale = $true
}
docker compose @profiles up -d --no-build --wait
if ($LASTEXITCODE) { Stop-WithMessage 'RepoMind did not start. The lines above say why. If a port is taken, set REPOMIND_PORT or POSTGRES_PORT in .env.' }

if ($LocalAI) {
    # A dropped connection is common in a download this size. Each try continues where the last one stopped.
    foreach ($try in 1..5) {
        docker compose --profile local-ai exec -T ollama ollama pull $model
        if (-not $LASTEXITCODE) { break }
        Start-Sleep 5
    }
    if ($LASTEXITCODE) { Stop-WithMessage 'The local model could not be downloaded. Check the internet connection and run this again.' }
}
$address = 'http://' + (docker compose --profile full port app 8000)
Write-Host "`nRepoMind is running at $address" -ForegroundColor Green
if ($LocalAI) { Write-Host 'To use the local model, open AI settings and choose "Local model (Ollama)".' }
Write-Host 'To stop it, run stop.cmd. Your indexed repositories are kept.'
if ($stale) { Write-Host 'The update could not be built, so the version built earlier is running. Check the internet connection, then run this again.' -ForegroundColor Yellow }
if (-not $NoBrowser) { Start-Process $address }
