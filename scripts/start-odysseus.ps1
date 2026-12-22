# Start Odysseus for Delayu invest AI-chat demo.
# Prerequisites: Docker Desktop running (needs WSL2), vendor/odysseus cloned.
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
if (-not (Test-Path "$root\vendor\odysseus\docker-compose.yml")) {
    throw "Missing vendor/odysseus — clone first (see docs/odysseus-local.md)"
}
$env:Path = "C:\Program Files\Docker\Docker\resources\bin;" + $env:Path
docker info | Out-Null
Set-Location $root
docker compose `
  -f vendor/odysseus/docker-compose.yml `
  -f deploy/odysseus/compose.delayu.yml `
  up -d --build
Write-Host "Odysseus starting on http://127.0.0.1:7000"
Write-Host "Admin password: docker compose -f vendor/odysseus/docker-compose.yml logs odysseus"
