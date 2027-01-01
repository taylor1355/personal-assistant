<#
.SYNOPSIS
  Set up the email sorter in its own Windows account, then sort mail once.

.DESCRIPTION
  Run it yourself, as `mail-sorter`, from docs/EMAIL_SORTER.md. Never through an
  assistant session: whoever holds the saved sign-in can read all your mail.

  It checks that it can reach the model on this PC, installs uv if it's missing,
  makes the data folder and closes it to other accounts, waits for the Google
  client you download, opens the read-only Gmail sign-in, and sorts once.

  Safe to run again: it skips what is already done, and then only sorts new mail.
  It changes nothing in Gmail, and it prints counts, never mail.

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts\setup_email_sorter.ps1

.EXAMPLE
  powershell -ExecutionPolicy Bypass -File scripts\setup_email_sorter.ps1 -SignInAgain
#>
param(
  [string]$Model = "qwen3.8:27b",
  [string]$Account = "mail-sorter",
  [switch]$SignInAgain
)

# Windows PowerShell 5.1 reads a script without a byte-order mark in the PC's own
# code page, so this file stays plain ASCII.
$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent $PSScriptRoot
$Data = Join-Path $env:LOCALAPPDATA "mail"
$ClientFile = Join-Path $Data "client_secret.json"
$SignInFile = Join-Path $Data "gmail_sign_in.json"
$Downloads = Join-Path $env:USERPROFILE "Downloads"

function Write-Step([string]$Text) {
  Write-Host ""
  Write-Host "== $Text"
}

function Stop-Setup([string]$Text) {
  Write-Host ""
  Write-Host "Stopped: $Text"
  exit 1
}

function Test-Elevated {
  $me = [Security.Principal.WindowsIdentity]::GetCurrent()
  $admin = [Security.Principal.WindowsBuiltInRole]::Administrator
  return ([Security.Principal.WindowsPrincipal]$me).IsInRole($admin)
}

function Get-MySid {
  return [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
}

function Get-LocalModels {
  try {
    $tags = Invoke-RestMethod "http://127.0.0.1:11434/api/tags" -TimeoutSec 10
  } catch {
    Stop-Setup ("no answer from Ollama. Switch to your own account, check that Ollama is " +
      "running, and come back with Switch user. Signing out would close it.")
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
  Write-Host "In the browser that opens, signed in only to the Google account whose mail you want sorted:"
  Write-Host "  1. Create a new project just for this, and choose Desktop app."
  Write-Host "  2. Read and accept the terms, and continue."
  Write-Host "  3. Press Download JSON before you close that window. Google shows the secret only once."
  Write-Host "Waiting for the file in Downloads. Ctrl+C stops, and running this again goes on from here."
  Start-Process "https://console.cloud.google.com/auth/overview/personal"
  while ($true) {
    # Firefox holds the final name with an empty file until the download is complete.
    $files = @(Get-ChildItem $Downloads -Filter "client_secret*.json" -ErrorAction SilentlyContinue |
      Where-Object { $_.Length -gt 0 })
    if ($files.Count -gt 1) {
      Stop-Setup "Downloads holds more than one client_secret file. Keep the right one and run this again."
    }
    if ($files.Count -eq 1) {
      $problem = Get-ClientProblem $files[0].FullName
      if ($problem) {
        Stop-Setup "$($files[0].Name) can't be used: $problem. Delete it, make a Desktop app client, and run this again."
      }
      Move-Item $files[0].FullName $ClientFile
      return
    }
    Start-Sleep -Seconds 2
  }
}

# --- Checks, before anything changes ----------------------------------------

if ($env:USERNAME -ne $Account) {
  Stop-Setup "this is the account '$env:USERNAME'. Switch to '$Account', so that no assistant session can open the mail."
}
if (Test-Elevated) {
  Stop-Setup "this window runs as administrator. Open an ordinary PowerShell window."
}

Write-Step "The model on this PC"
$models = Get-LocalModels
if ($models -notcontains $Model -and $models -notcontains "${Model}:latest") {
  Stop-Setup "Ollama has no $Model. It has: $($models -join ', '). Add -Model and one of those names."
}
Write-Host "$Model is there."

# --- Program and data folder ------------------------------------------------

Write-Step "uv, which runs the sorter"
$uv = Find-Uv
if (-not $uv) {
  # In a window of its own, because the installer ends the window it runs in when it fails.
  & powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://astral.sh/uv/install.ps1 | iex"
  $uv = Find-Uv
  if (-not $uv) { Stop-Setup "uv didn't install. Its own message is above." }
}
Write-Host "uv is there."

Write-Step "The data folder"
New-Item -ItemType Directory -Force $Data | Out-Null
# This account, Windows itself and administrators, whatever the folder above allows.
$full = "(OI)(CI)F"
& icacls $Data /inheritance:r /grant:r "*$(Get-MySid):$full" "*S-1-5-18:$full" "*S-1-5-32-544:$full" /Q | Out-Null
if ($LASTEXITCODE -ne 0) { Stop-Setup "the data folder couldn't be closed to other accounts." }
Write-Host "It's closed to other standard accounts."

# --- Google -----------------------------------------------------------------

if ($SignInAgain -and (Test-Path $SignInFile)) { Remove-Item $SignInFile }

if (-not (Test-Path $SignInFile)) {
  if (-not (Test-Path $ClientFile)) {
    Write-Step "Your Google client"
    Wait-ForClient
  }

  Write-Step "Gmail API"
  $project = (Get-Content $ClientFile -Raw | ConvertFrom-Json).installed.project_id
  Start-Process ("https://console.cloud.google.com/apis/library/gmail.googleapis.com?project=" +
    [uri]::EscapeDataString("$project"))
  Read-Host "Press Enable on the page that opens, then press Enter here" | Out-Null

  Write-Step "Sign in to Gmail"
  Write-Host "Google should ask only to view your email. If it asks for more, close the page."
  & $uv run --no-project --with google-auth-oauthlib==1.6.0 python (Join-Path $PSScriptRoot "google_oauth_setup.py") `
    gmail --client-secret $ClientFile --token-out $SignInFile
  if ($LASTEXITCODE -ne 0 -or -not (Test-Path $SignInFile)) {
    Stop-Setup "Gmail isn't signed in. Run this again to retry only that."
  }
  Write-Host "Now sign out of Google in that browser. The sorter doesn't need it."
}

# --- First run --------------------------------------------------------------

Write-Step "Sort once"
Write-Host "This loads the model, so close games and Godot runs first. The first time also installs packages."
Read-Host "Press Enter to start" | Out-Null
Push-Location $RepoRoot
try {
  & $uv run --project agent --locked python -m personal_assistant_agent.mail.run --data $Data --model $Model
  $code = $LASTEXITCODE
} finally {
  Pop-Location
}
if ($code -ne 0) {
  Write-Host "If Gmail answered with status 403, the Gmail API isn't on yet: enable it, wait a minute, run this again."
  Write-Host "If the sign-in is the problem, run this again with -SignInAgain."
  Stop-Setup "the mail wasn't sorted. Everything before this step is done and stays."
}

Write-Host ""
Write-Host "Done. Those counts are safe to share. If one of those lines starts with 'problem', run this again."
Write-Host "Last check, back in your own account: this should say that access is denied."
Write-Host "  dir `"$Data`""
