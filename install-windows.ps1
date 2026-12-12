# AlwaysBot on Windows. Run from the repo folder:
#   powershell -ExecutionPolicy Bypass -File .\install-windows.ps1

$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot

if (Get-Command py -ErrorAction SilentlyContinue) {
    $py = "py"
    $prefix = @("-3")
} elseif (Get-Command python -ErrorAction SilentlyContinue) {
    $py = "python"
    $prefix = @()
} else {
    Write-Host "Python n'est pas installé. Installation..."
    winget install -e --id Python.Python.3.12 --accept-package-agreements --accept-source-agreements
    Write-Host "Ferme PowerShell, rouvre-le, puis relance ce script."
    exit 0
}

& $py @prefix -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)"
if ($LASTEXITCODE -ne 0) { throw "Il faut Python 3.11 ou plus." }

New-Item -ItemType Directory -Force -Path "data" | Out-Null
if (-not (Test-Path ".env")) { Copy-Item ".env.example" ".env" }

$env:PYTHONPATH = "src"
& $py @prefix -m alwaysbot health

Write-Host ""
Write-Host "AlwaysBot est prêt sur ce PC."
Write-Host "Pour le lancer :"
Write-Host '  $env:PYTHONPATH = "src"'
Write-Host "  $py $($prefix -join ' ') -m alwaysbot serve"
Write-Host "Puis ouvre http://127.0.0.1:8787"
