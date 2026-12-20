# Registers (or removes) the "FinancialDataCollector News" scheduled task: every 15 minutes from 06:00 to 20:30 local
# time, every day, running scripts\run_news.ps1 (one `fdc news` poll: the news wire and intraday snapshots).
# A start that arrives while a poll runs is dropped (the next one catches up from the cursor). Runs on battery too.
# Usage:  .\scripts\schedule_news.ps1        .\scripts\schedule_news.ps1 -Remove
param([switch]$Remove)
$taskName = "FinancialDataCollector News"
if ($Remove) {
  Unregister-ScheduledTask -TaskName $taskName -Confirm:$false -ErrorAction SilentlyContinue
  Write-Host "removed task '$taskName'"
  exit 0
}
$script = Join-Path $PSScriptRoot "run_news.ps1"
$action = New-ScheduledTaskAction -Execute "powershell.exe" -Argument "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$script`""
$daily = New-ScheduledTaskTrigger -Daily -At "06:00"
$daily.StartBoundary = "2026-11-11T06:00:00"
$daily.Repetition = (New-ScheduledTaskTrigger -Once -At "06:00" -RepetitionInterval (New-TimeSpan -Minutes 15) -RepetitionDuration (New-TimeSpan -Hours 14 -Minutes 31)).Repetition
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Minutes 10) -MultipleInstances IgnoreNew -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $daily -Settings $settings -Force | Out-Null
Write-Host "registered task '$taskName' (every 15 min, 06:00-20:30) -> $script"
