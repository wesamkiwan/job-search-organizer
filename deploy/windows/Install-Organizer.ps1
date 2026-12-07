<#
.SYNOPSIS
    Sets the organizer up on this PC, once: data folder, secret key, login, desktop icon.

.DESCRIPTION
    Run it in a terminal from the project folder:
        powershell -ExecutionPolicy Bypass -File deploy\windows\Install-Organizer.ps1
    Running it again is safe: it keeps the data folder, the secret key and the login that
    already exist, and only creates the icons again.

.PARAMETER ImportFrom
    A folder with an existing db.sqlite3 (and media folder), e.g. the project folder. They are
    copied into the new data folder. Only allowed while the data folder has no database yet.
#>
param(
    [string]$DataDir = (Join-Path $env:USERPROFILE "JobSearchOrganizer"),
    [int]$Port = 8765,
    [string]$ImportFrom
)

$ErrorActionPreference = "Stop"
$ComposeFile = Join-Path $PSScriptRoot "compose.yaml"
$Launcher = Join-Path $PSScriptRoot "Start-Organizer.ps1"
$Database = Join-Path $DataDir "db.sqlite3"
$EnvFile = Join-Path $DataDir "organizer.env"
$IconFile = Join-Path $DataDir "organizer.ico"

function Write-Step([string]$Text) { Write-Host "`n==> $Text" -ForegroundColor Green }

# --- 1. Data folder -----------------------------------------------------------------
Write-Step "Data folder: $DataDir"
New-Item -ItemType Directory -Force $DataDir | Out-Null

if ($ImportFrom) {
    if (Test-Path $Database) { throw "$Database already exists; refusing to overwrite it." }
    Copy-Item (Join-Path $ImportFrom "db.sqlite3") $Database
    $media = Join-Path $ImportFrom "media"
    if (Test-Path $media) { Copy-Item $media (Join-Path $DataDir "media") -Recurse }
    Write-Host "Copied the database (and documents) from $ImportFrom"
}

# --- 2. Secret key ------------------------------------------------------------------
# Django signs the login cookie with it. It's made once and must stay the same, otherwise
# every restart would log you out. It lives next to the data, never in git.
if (-not (Test-Path $EnvFile)) {
    $chars = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789!@%^&*(-_=+)"
    $bytes = New-Object byte[] 50
    [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    $key = -join ($bytes | ForEach-Object { $chars[$_ % $chars.Length] })
    # ASCII: Docker can't read the invisible "BOM" that UTF-8 files from PowerShell 5.1 start with.
    Set-Content -Path $EnvFile -Value "DJANGO_SECRET_KEY=$key" -Encoding Ascii
    Write-Host "Created a new secret key."
} else {
    Write-Host "Keeping the existing secret key."
}

# --- 3. Start the app ---------------------------------------------------------------
Write-Step "Starting the app (the first time downloads it, which can take a minute)"
& $Launcher -DataDir $DataDir -Port $Port -NoBrowser
if ($LASTEXITCODE -ne 0) { throw "The app did not start." }

# --- 4. Login -----------------------------------------------------------------------
$env:ORGANIZER_DATA = $DataDir
$env:ORGANIZER_PORT = "$Port"
$count = docker compose -f $ComposeFile exec -T web python manage.py shell -c `
    "from django.contrib.auth import get_user_model as m; print(m().objects.count())" |
    Select-Object -Last 1
if ([int]$count -eq 0) {
    Write-Step "Create your login (username and password for the app)"
    docker compose -f $ComposeFile exec web python manage.py createsuperuser
    if ($LASTEXITCODE -ne 0) { throw "Creating the login failed. Run this script again." }
} else {
    Write-Host "A login already exists."
}

# --- 5. Icon file -------------------------------------------------------------------
# A pine-green square with a white "J", drawn here so the repository needs no image file.
# An .ico file may simply contain a PNG picture (Windows Vista and newer).
Add-Type -AssemblyName System.Drawing
$size = 256
$bitmap = New-Object System.Drawing.Bitmap $size, $size
$g = [System.Drawing.Graphics]::FromImage($bitmap)
$g.SmoothingMode = "AntiAlias"
$g.TextRenderingHint = "AntiAliasGridFit"
$path = New-Object System.Drawing.Drawing2D.GraphicsPath
$r = 56
$path.AddArc(0, 0, $r, $r, 180, 90); $path.AddArc($size - $r, 0, $r, $r, 270, 90)
$path.AddArc($size - $r, $size - $r, $r, $r, 0, 90); $path.AddArc(0, $size - $r, $r, $r, 90, 90)
$path.CloseFigure()
$g.FillPath((New-Object System.Drawing.SolidBrush ([System.Drawing.ColorTranslator]::FromHtml("#2f5d50"))), $path)
$font = New-Object System.Drawing.Font "Segoe UI", 150, ([System.Drawing.FontStyle]::Bold), ([System.Drawing.GraphicsUnit]::Pixel)
$format = New-Object System.Drawing.StringFormat
$format.Alignment = "Center"; $format.LineAlignment = "Center"
$g.DrawString("J", $font, [System.Drawing.Brushes]::White, (New-Object System.Drawing.RectangleF 0, 8, $size, $size), $format)
$g.Dispose()
$png = New-Object System.IO.MemoryStream
$bitmap.Save($png, [System.Drawing.Imaging.ImageFormat]::Png)
$bitmap.Dispose()
$pngBytes = $png.ToArray()
$ico = New-Object System.IO.BinaryWriter ([System.IO.File]::Create($IconFile))
$ico.Write([uint16]0); $ico.Write([uint16]1); $ico.Write([uint16]1)    # header: icon, 1 image
$ico.Write([byte]0); $ico.Write([byte]0); $ico.Write([byte]0); $ico.Write([byte]0)  # 256x256
$ico.Write([uint16]1); $ico.Write([uint16]32)                         # planes, bits per pixel
$ico.Write([uint32]$pngBytes.Length); $ico.Write([uint32]22)          # size, where it starts
$ico.Write($pngBytes)
$ico.Close()

# --- 6. Shortcuts -------------------------------------------------------------------
Write-Step "Creating the icons"
$shell = New-Object -ComObject WScript.Shell
$startMenu = Join-Path ([Environment]::GetFolderPath("Programs")) "Job Search Organizer"
New-Item -ItemType Directory -Force $startMenu | Out-Null
$common = "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File `"$Launcher`" -DataDir `"$DataDir`" -Port $Port"
$shortcuts = @(
    @{ Path = Join-Path ([Environment]::GetFolderPath("Desktop")) "Job Search Organizer.lnk"; Args = $common; Text = "Open the Job Search Organizer" },
    @{ Path = Join-Path $startMenu "Job Search Organizer.lnk"; Args = $common; Text = "Open the Job Search Organizer" },
    @{ Path = Join-Path $startMenu "Update Job Search Organizer.lnk"; Args = "$common -Update"; Text = "Download the newest version, then open it" }
)
foreach ($s in $shortcuts) {
    $link = $shell.CreateShortcut($s.Path)
    $link.TargetPath = Join-Path $env:SystemRoot "System32\WindowsPowerShell\v1.0\powershell.exe"
    $link.Arguments = $s.Args
    $link.WorkingDirectory = $PSScriptRoot
    $link.IconLocation = $IconFile
    $link.Description = $s.Text
    $link.Save()
    Write-Host "  $($s.Path)"
}

Write-Step "Done. Double-click 'Job Search Organizer' on the desktop."
Write-Host "Your data lives in $DataDir - back up this folder."
Start-Process "http://localhost:$Port/"
