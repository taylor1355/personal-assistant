<#
.SYNOPSIS
  Set up the email sorter in this Windows account, and run it every three hours.

.DESCRIPTION
  An assistant session may run this. It asks nothing in this window and prints no
  key and no mail. The user's part is in the browser: make the Google client, allow
  the read-only sign-in, and press Enable for the Gmail API if that page opens.
  See docs/EMAIL_SORTER.md.

  It needs no administrator, and it works for the account that runs it. Safe to run again: it skips what is already done. It
  changes nothing in Gmail.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts\setup_email_sorter.ps1

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts\setup_email_sorter.ps1 -SignInAgain

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts\setup_email_sorter.ps1 -Stop
#>
param(
  [string]$Model = "qwen3.8:27b",
  # A client file from Google that is already on this PC. Without it, the script
  # waits for one to arrive in Downloads.
  [string]$ClientFile,
  [int]$WaitMinutes = 30,
  [string]$TaskName = "PA-EmailSorter",
  [switch]$SignInAgain,
  # Skips the model and Google, for example after the repo moved to another folder.
  [switch]$ScheduleOnly,
  # Only takes away the schedule. The data folder and the sign-in stay.
  [switch]$Stop
)

# Windows PowerShell 5.1 reads a script without a byte-order mark in the PC's own
# code page, so this file stays plain ASCII.
$ErrorActionPreference = "Stop"

$Started = Get-Date
$RepoRoot = Split-Path -Parent $PSScriptRoot
$Data = Join-Path $env:LOCALAPPDATA "mail"
$SavedClient = Join-Path $Data "client_secret.json"
$SignInFile = Join-Path $Data "gmail_sign_in.json"
$Results = Join-Path $Data "results"
$Python = Join-Path $RepoRoot "agent\.venv\Scripts\python.exe"
$PythonNoWindow = Join-Path $RepoRoot "agent\.venv\Scripts\pythonw.exe"
$Module = "personal_assistant_agent.mail.scheduled"

function Write-Step([string]$Text) {
  Write-Host ""
  Write-Host "== $Text"
}

function Stop-Setup([string]$Text) {
  Write-Host ""
  Write-Host "Stopped: $Text"
  exit 1
}

function Get-MySid {
  return [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
}

function Get-LocalModels {
  try {
    $tags = Invoke-RestMethod "http://127.0.0.1:11434/api/tags" -TimeoutSec 10
  } catch {
    Stop-Setup "no answer from Ollama. Start it, then run this again."
  }
  return @($tags.models | ForEach-Object { $_.name })
}

function Find-Uv {
  $found = Get-Command uv -ErrorAction SilentlyContinue
  if ($found) { return $found.Source }
  # A window that was open during the install doesn't have uv on its path yet.
  $installed = Join-Path $env:USERPROFILE ".local\bin\uv.exe"
  if (Test-Path $installed) { return $installed }
  return $null
}

function Get-Downloads {
  # The folder can be moved, to another drive for example.
  $key = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders"
  $moved = (Get-ItemProperty $key -ErrorAction SilentlyContinue)."{374DE290-123F-4565-9164-39C4925E467B}"
  if ($moved) { return [Environment]::ExpandEnvironmentVariables($moved) }
  return Join-Path $env:USERPROFILE "Downloads"
}

function Get-ClientProblem([string]$Path) {
  try {
    $json = Get-Content $Path -Raw | ConvertFrom-Json
  } catch {
    return "it isn't a client file from Google"
  }
  if (-not $json.installed) { return "it isn't for a Desktop app" }
  if (-not $json.installed.client_secret) { return "it holds no secret" }
  return $null
}

function Wait-ForClient {
  $downloads = Get-Downloads
  Write-Host "For the user, in the browser that opens, signed in to the Google account whose mail is to be sorted:"
  Write-Host "  1. Create a new project just for this, and choose Desktop app."
  Write-Host "  2. Read and accept the terms, and continue."
  Write-Host "  3. Press Download JSON before closing that window. Google shows the secret only once."
  Write-Host "Waiting up to $WaitMinutes minutes for the file in $downloads."
  Start-Process "https://console.cloud.google.com/auth/overview/personal"
  $limit = (Get-Date).AddMinutes($WaitMinutes)
  while ((Get-Date) -lt $limit) {
    # Only files from after the start: an older one can belong to another project, such
    # as the calendar's. Firefox holds the final name with an empty file until the
    # download is complete.
    $files = @(Get-ChildItem $downloads -Filter "client_secret*.json" -ErrorAction SilentlyContinue |
      Where-Object { $_.Length -gt 0 -and ($_.LastWriteTime -ge $Started -or $_.CreationTime -ge $Started) })
    if ($files.Count -gt 1) {
      Stop-Setup "more than one client file arrived. Run this again with -ClientFile and the right one."
    }
    if ($files.Count -eq 1) { return $files[0].FullName }
    Start-Sleep -Seconds 2
  }
  Stop-Setup "no client file arrived. Run this again when there is time, or with -ClientFile if it is saved elsewhere."
}

function Test-SignIn {
  # Its words say what is wrong and quote neither mail nor keys.
  return (& $Python -m $Module --data $Data --model $Model --check | Out-String).Trim()
}

if ($Stop) {
  Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction SilentlyContinue
  Write-Host "The sorter no longer runs by itself. The mail folder is still at $Data."
  exit 0
}

if (-not $ScheduleOnly) {
  Write-Step "The model on this PC"
  $models = Get-LocalModels
  if ($models -notcontains $Model -and $models -notcontains "${Model}:latest") {
    Stop-Setup "Ollama has no $Model. It has: $($models -join ', '). Add -Model and one of those names."
  }
  Write-Host "$Model is there."
}

# --- Program and data folder ------------------------------------------------

Write-Step "The program"
$uv = Find-Uv
if (-not $uv) {
  # In a window of its own, because the installer ends the window it runs in when it fails.
  & powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://astral.sh/uv/install.ps1 | iex"
  $uv = Find-Uv
  if (-not $uv) { Stop-Setup "uv didn't install. Its own message is above." }
}
& $uv sync --project (Join-Path $RepoRoot "agent") --locked --quiet
if ($LASTEXITCODE -ne 0 -or -not (Test-Path $Python)) { Stop-Setup "the repo's packages didn't install." }
Write-Host "It's installed."

Write-Step "The data folder"
New-Item -ItemType Directory -Force $Data | Out-Null
# This account, Windows itself and administrators, whatever the folder above allows.
$full = "(OI)(CI)F"
& icacls $Data /inheritance:r /grant:r "*$(Get-MySid):$full" "*S-1-5-18:$full" "*S-1-5-32-544:$full" /Q | Out-Null
if ($LASTEXITCODE -ne 0) { Stop-Setup "the data folder couldn't be closed to other accounts." }
Write-Host "It's closed to other accounts on this PC."

# --- Google -----------------------------------------------------------------

if (-not $ScheduleOnly) {
  if ($SignInAgain -and (Test-Path $SignInFile)) { Remove-Item $SignInFile }

  if (-not (Test-Path $SignInFile)) {
    if ($ClientFile -or -not (Test-Path $SavedClient)) {
      Write-Step "The Google client"
      $found = if ($ClientFile) { $ClientFile } else { Wait-ForClient }
      if (-not (Test-Path $found)) { Stop-Setup "there is no file at $found." }
      $problem = Get-ClientProblem $found
      if ($problem) { Stop-Setup "$(Split-Path -Leaf $found) can't be used: $problem." }
      if ($ClientFile) { Copy-Item $found $SavedClient -Force } else { Move-Item $found $SavedClient -Force }
      Write-Host "It's in the data folder."
    }

    Write-Step "Sign in to Gmail"
    Write-Host "For the user: Google should ask only to view email. If it asks for more, close the page."
    & $uv run --no-project --with google-auth-oauthlib==1.6.0 python (Join-Path $PSScriptRoot "google_oauth_setup.py") `
      gmail --client-secret $SavedClient --token-out $SignInFile
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path $SignInFile)) {
      Stop-Setup "Gmail isn't signed in. Run this again to retry only that."
    }
  }

  Write-Step "The Gmail API"
  $answer = Test-SignIn
  if ($answer -match "status 403") {
    Write-Host "For the user: press Enable on the page that opens. Waiting up to $WaitMinutes minutes."
    $project = (Get-Content $SavedClient -Raw | ConvertFrom-Json).installed.project_id
    Start-Process ("https://console.cloud.google.com/apis/library/gmail.googleapis.com?project=" +
      [uri]::EscapeDataString("$project"))
    $limit = (Get-Date).AddMinutes($WaitMinutes)
    while ($answer -match "status 403" -and (Get-Date) -lt $limit) {
      Start-Sleep -Seconds 15
      $answer = Test-SignIn
    }
  }
  if ($answer -notmatch "the Gmail sign-in works") {
    Stop-Setup "$answer. If the sign-in is the problem, run this again with -SignInAgain."
  }
  Write-Host "Gmail answers."
}

# --- Schedule ---------------------------------------------------------------

Write-Step "The schedule"
$arguments = '-m {0} --data "{1}" --model "{2}"' -f $Module, $Data, $Model
$action = New-ScheduledTaskAction -Execute $PythonNoWindow -Argument $arguments -WorkingDirectory $RepoRoot
# 2:15, 5:15, 8:15 and so on, which keeps clear of the 7 AM briefing's model.
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).Date.AddMinutes(135) `
  -RepetitionInterval (New-TimeSpan -Hours 3) -RepetitionDuration ([TimeSpan]::FromDays(3650))
# The run stops reading after 45 minutes by itself. This is for one that hangs.
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -MultipleInstances IgnoreNew `
  -ExecutionTimeLimit (New-TimeSpan -Hours 1) -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName $TaskName -Action $action -Trigger $trigger -Settings $settings -Force `
  -Description "Sorts new mail with the model on this PC. Changes nothing in Gmail." | Out-Null
Write-Host "'$TaskName' runs every three hours, when the graphics card and memory have room."

Write-Step "The first run"
$first = Join-Path $Results "sorter.txt"
if (Test-Path $first) { Remove-Item $first }
Start-ScheduledTask -TaskName $TaskName
$limit = (Get-Date).AddMinutes(10)
while (-not (Test-Path $first) -and (Get-Date) -lt $limit) { Start-Sleep -Seconds 2 }
if (-not (Test-Path $first)) { Stop-Setup "the first run has left no result after 10 minutes." }
Get-Content $first | Write-Host
Write-Host ""
Write-Host "Done. The comparison and the survey follow in the same run. Counts are in $Results"
