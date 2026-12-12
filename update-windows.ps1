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
curl.exe -L -o (Join-Path $env:USERPROFILE "alwaysbot.zip") "https://github.com/annaoptimus/alwaysbot/archive/refs/heads/main.zip"
if (Test-Path $root) {
    $keep = Join-Path $env:TEMP "alwaysbot-keep"
    if (Test-Path $keep) { Remove-Item $keep -Recurse -Force }
    New-Item -ItemType Directory -Force -Path $keep | Out-Null
    $envFile = Join-Path $app ".env"
    $data = Join-Path $app "data"
    if (Test-Path $envFile) { Copy-Item $envFile (Join-Path $keep ".env") }
    if (Test-Path $data) { Copy-Item $data (Join-Path $keep "data") -Recurse }
    $stamp = Get-Date -Format "yyyyMMdd-HHmmss"
    $backup = Join-Path $env:USERPROFILE "AlwaysBot-backups\$stamp"
    New-Item -ItemType Directory -Force -Path $backup | Out-Null
    if (Test-Path $envFile) { Copy-Item $envFile (Join-Path $backup ".env") }
    if (Test-Path $data) { Copy-Item $data (Join-Path $backup "data") -Recurse }
    Remove-Item $root -Recurse -Force
}
Expand-Archive (Join-Path $env:USERPROFILE "alwaysbot.zip") -DestinationPath $root -Force
$envFile = Join-Path $app ".env"
$data = Join-Path $app "data"
$keep = Join-Path $env:TEMP "alwaysbot-keep"
if (Test-Path (Join-Path $keep ".env")) { Copy-Item (Join-Path $keep ".env") $envFile -Force }
elseif (-not (Test-Path $envFile)) { Copy-Item (Join-Path $app ".env.example") $envFile }
if (Test-Path (Join-Path $keep "data")) { Copy-Item (Join-Path $keep "data") $data -Recurse -Force }
New-Item -ItemType Directory -Force -Path $data | Out-Null

$desktop = [Environment]::GetFolderPath("Desktop")
$cmd = Join-Path $desktop "AlwaysBot.cmd"
@"
@echo off
curl.exe -L -o "%TEMP%\ab-update.ps1" https://raw.githubusercontent.com/annaoptimus/alwaysbot/main/update-windows.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File "%TEMP%\ab-update.ps1"
"@ | Set-Content -Path $cmd -Encoding ASCII

Write-Host "AlwaysBot est à jour. La fenêtre du serveur va s'ouvrir."
Start-Process powershell.exe -ArgumentList @("-NoExit", "-NoProfile", "-Command", "Set-Location '$app'; `$env:PYTHONPATH='src'; & '$python' -m alwaysbot serve")
