<#
.SYNOPSIS
    Starts the organizer on this PC and opens it in the browser. The desktop icon runs this.

.DESCRIPTION
    1. Starts Docker Desktop if it isn't running yet and waits for it.
    2. Starts the organizer's container (compose.yaml next to this file).
    3. Waits until the app answers, then opens it in the default browser.
    If everything already runs, steps 1 and 2 change nothing and take about a second. Errors
    appear in a message box, because the icon runs this script without a visible window.

.PARAMETER Update
    Downloads the newest released version first, then starts it. Your data is not touched.

.PARAMETER NoBrowser
    Starts the app without opening the browser (used by Install-Organizer.ps1).
#>
param(
    [switch]$Update,
    [switch]$NoBrowser,
    [string]$DataDir = (Join-Path $env:USERPROFILE "JobSearchOrganizer"),
    [int]$Port = 8765
)

$ErrorActionPreference = "Stop"
$ComposeFile = Join-Path $PSScriptRoot "compose.yaml"
$Url = "http://localhost:$Port/"

function Show-Error([string]$Message) {
    Add-Type -AssemblyName PresentationFramework
    [System.Windows.MessageBox]::Show($Message, "Job Search Organizer", "OK", "Error") | Out-Null
    exit 1
}

function Test-DockerEngine {
    # Windows PowerShell 5.1 would turn Docker's "not running" message into a script error.
    $ErrorActionPreference = "Continue"
    docker info --format "{{.ServerVersion}}" *> $null
    return $LASTEXITCODE -eq 0
}

function Find-DockerDesktop {
    $candidates = @(
        (Join-Path $env:LOCALAPPDATA "Programs\DockerDesktop\Docker Desktop.exe"),  # per-user install
        (Join-Path $env:ProgramFiles "Docker\Docker\Docker Desktop.exe")            # all-users install
    )
    return $candidates | Where-Object { Test-Path $_ } | Select-Object -First 1
}

function Test-AppAnswers {
    try {
        $response = Invoke-WebRequest "$($Url)accounts/login/" -UseBasicParsing -TimeoutSec 3
        return $response.StatusCode -eq 200
    } catch {
        return $false
    }
}

# --- Checks -----------------------------------------------------------------------
if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    Show-Error "Docker Desktop is not installed. Install it from docker.com, then try again."
}
if (-not (Test-Path (Join-Path $DataDir "organizer.env"))) {
    Show-Error "The organizer is not set up yet. Run Install-Organizer.ps1 once first.`n`n($PSScriptRoot)"
}

# These two values fill in the ${...} placeholders in compose.yaml.
$env:ORGANIZER_DATA = $DataDir
$env:ORGANIZER_PORT = "$Port"

# --- 1. Docker Desktop --------------------------------------------------------------
if (-not (Test-DockerEngine)) {
    $dockerDesktop = Find-DockerDesktop
    if (-not $dockerDesktop) { Show-Error "Docker Desktop was not found. Please start it by hand." }
    Start-Process $dockerDesktop
    $deadline = (Get-Date).AddMinutes(3)
    while (-not (Test-DockerEngine)) {
        if ((Get-Date) -gt $deadline) { Show-Error "Docker Desktop did not start within 3 minutes." }
        Start-Sleep -Seconds 2
    }
}

# --- 2. The container ---------------------------------------------------------------
if ($Update) {
    docker compose -f $ComposeFile pull
    if ($LASTEXITCODE -ne 0) { Show-Error "Could not download the new version. Is the PC online?" }
}
# "up -d" starts the container in the background, or does nothing if it already runs as
# described. After "pull", or with another data folder, it replaces the container; the data
# itself is never inside the container, so nothing is lost.
docker compose -f $ComposeFile up -d
if ($LASTEXITCODE -ne 0) { Show-Error "The organizer's container could not be started." }

# --- 3. Wait until the app answers, then open it ----------------------------------
# On start the container first applies database migrations; that can take a few seconds.
$deadline = (Get-Date).AddSeconds(90)
while (-not (Test-AppAnswers)) {
    if ((Get-Date) -gt $deadline) {
        Show-Error "The organizer did not answer. See its log with:`n`ndocker compose -f `"$ComposeFile`" logs"
    }
    Start-Sleep -Seconds 1
}
if (-not $NoBrowser) { Start-Process $Url }
