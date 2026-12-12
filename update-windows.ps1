# Met à jour AlwaysBot et le relance. Le raccourci du bureau appelle ce fichier.
$ErrorActionPreference = "Stop"
$root = Join-Path $env:USERPROFILE "alwaysbot-src"
$app = Join-Path $root "alwaysbot-main"
$python = Join-Path $env:LOCALAPPDATA "Programs\Python\Python312\python.exe"
if (-not (Test-Path $python)) { throw "Python est introuvable." }

Get-CimInstance Win32_Process -Filter "Name = 'python.exe'" | Where-Object { $_.CommandLine -match "alwaysbot" } | ForEach-Object {
    Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
}

Write-Host "Téléchargement..."
$zip = Join-Path $env:USERPROFILE "alwaysbot.zip"
curl.exe -L -o $zip "https://github.com/annaoptimus/alwaysbot/archive/refs/heads/main.zip"

# Le code téléchargé fait la sauvegarde, pour qu'aucun secret ne parte en clair.
$stage = Join-Path $env:TEMP "alwaysbot-stage"
if (Test-Path $stage) { Remove-Item $stage -Recurse -Force }
Expand-Archive $zip -DestinationPath $stage -Force
$stagedApp = Join-Path $stage "alwaysbot-main"
if (-not (Test-Path (Join-Path $stagedApp "src\alwaysbot\backup.py"))) {
    $found = Get-ChildItem $stage -Directory | Select-Object -First 1
    if ($found) { $stagedApp = $found.FullName }
}

$keep = Join-Path $env:TEMP "alwaysbot-keep"
if (Test-Path $root) {
    if (Test-Path $keep) { Remove-Item $keep -Recurse -Force }
    New-Item -ItemType Directory -Force -Path $keep | Out-Null
    $envFile = Join-Path $app ".env"
    $data = Join-Path $app "data"
    $keyDir = Join-Path $app ".alwaysbot"
    if (Test-Path $envFile) { Copy-Item $envFile (Join-Path $keep ".env") }
    if (Test-Path $data) { Copy-Item $data (Join-Path $keep "data") -Recurse }
    if (Test-Path $keyDir) { Copy-Item $keyDir (Join-Path $keep ".alwaysbot") -Recurse }
    $env:PYTHONPATH = Join-Path $stagedApp "src"
    $env:ALWAYSBOT_BACKUP_HOME = $data
    $env:ALWAYSBOT_BACKUP_DEST = Join-Path $env:USERPROFILE "AlwaysBot-backups"
    & $python -c "import os; from pathlib import Path; from alwaysbot.backup import backup; backup(Path(os.environ['ALWAYSBOT_BACKUP_HOME']), Path(os.environ['ALWAYSBOT_BACKUP_DEST']))"
    if ($LASTEXITCODE -ne 0) { throw "La sauvegarde avant mise à jour a échoué." }
    Remove-Item $root -Recurse -Force
}

Expand-Archive $zip -DestinationPath $root -Force
$envFile = Join-Path $app ".env"
$data = Join-Path $app "data"
if (Test-Path (Join-Path $keep ".env")) { Copy-Item (Join-Path $keep ".env") $envFile -Force }
elseif (-not (Test-Path $envFile)) { Copy-Item (Join-Path $app ".env.example") $envFile }
if (Test-Path (Join-Path $keep "data")) { Copy-Item (Join-Path $keep "data") $data -Recurse -Force }
if (Test-Path (Join-Path $keep ".alwaysbot")) { Copy-Item (Join-Path $keep ".alwaysbot") (Join-Path $app ".alwaysbot") -Recurse -Force }
New-Item -ItemType Directory -Force -Path $data | Out-Null
if (Test-Path $keep) { Remove-Item $keep -Recurse -Force }
if (Test-Path $stage) { Remove-Item $stage -Recurse -Force }

$desktop = [Environment]::GetFolderPath("Desktop")
$cmd = Join-Path $desktop "AlwaysBot.cmd"
@"
@echo off
curl.exe -L -o "%TEMP%\ab-update.ps1" https://raw.githubusercontent.com/annaoptimus/alwaysbot/main/update-windows.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File "%TEMP%\ab-update.ps1"
"@ | Set-Content -Path $cmd -Encoding ASCII

Write-Host "AlwaysBot est à jour. La fenêtre du serveur va s'ouvrir."
Start-Process powershell.exe -ArgumentList @("-NoExit", "-NoProfile", "-Command", "Set-Location '$app'; `$env:PYTHONPATH='src'; & '$python' -m alwaysbot serve")
