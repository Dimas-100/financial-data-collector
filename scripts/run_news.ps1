# Runs one `fdc news` poll from the repo root and appends to the news log. Called by the scheduled task.
$ErrorActionPreference = "Continue"
$root = Split-Path -Parent $PSScriptRoot
$logDir = Join-Path $env:LOCALAPPDATA "financial-data-collector"
if (-not (Test-Path $logDir)) { New-Item -ItemType Directory -Path $logDir | Out-Null }
$log = Join-Path $logDir "news.log"
if ((Test-Path $log) -and ((Get-Item $log).Length -gt 1MB)) { Move-Item $log "$log.1" -Force }
$python = Join-Path $root ".venv\Scripts\python.exe"
Set-Location $root
$out = & $python -m financial_data_collector --root $root news --origin scheduled 2>&1
$code = $LASTEXITCODE
$stamp = (Get-Date).ToString("yyyy-MM-dd HH:mm:ss")
Add-Content -Path $log -Value "[$stamp] (exit $code) $($out -join ' ')"
exit $code
