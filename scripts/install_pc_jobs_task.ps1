<#
.SYNOPSIS
  Have this PC look for jobs in Linear every few minutes, or stop it.

.DESCRIPTION
  Registers a scheduled task for docs/PC_JOBS.md. It runs as the current user and
  needs no administrator. Run it from the checkout that the live assistant uses.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts\install_pc_jobs_task.ps1

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts\install_pc_jobs_task.ps1 -Uninstall
#>
param(
  [int]$IntervalMinutes = 5,
  [string]$TaskName = "PA-Jobs",
  [switch]$Uninstall
)

$ErrorActionPreference = "Stop"

if ($Uninstall) {
  Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
  Write-Host "This PC no longer looks for jobs."
  exit 0
}

$RepoRoot = Split-Path -Parent $PSScriptRoot
# pythonw has no window that could flash up every few minutes.
$python = Join-Path $RepoRoot "agent\.venv\Scripts\pythonw.exe"
if (-not (Test-Path $python)) { throw "No $python. Run 'uv sync --project agent' in $RepoRoot first." }
if (-not (Test-Path (Join-Path $RepoRoot ".env"))) { throw "No .env in $RepoRoot, so there is no Linear key." }

$action = New-ScheduledTaskAction -Execute $python -Argument "-m personal_assistant_agent.pc_jobs.run" `
  -WorkingDirectory $RepoRoot
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date) `
  -RepetitionInterval (New-TimeSpan -Minutes $IntervalMinutes) -RepetitionDuration ([TimeSpan]::FromDays(3650))
# IgnoreNew: one job at a time.
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew `
  -ExecutionTimeLimit (New-TimeSpan -Hours 1) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings -Force `
  -Description "Runs the kinds of job listed in docs/PC_JOBS.md." | Out-Null

Write-Host "Registered '$TaskName', every $IntervalMinutes minutes. Its log: $env:LOCALAPPDATA\pc-jobs\log.txt"
