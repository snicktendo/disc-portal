<#
.SYNOPSIS
    Downloads and configures the required ripping & media tools for DiscPortal
    (Redumper, FFmpeg, and MakeMKV). Does NOT include any firmware flashing tools.
#>
param(
    [switch]$SkipMakeMKV,
    [switch]$SkipFFmpeg,
    [switch]$SkipRedumper
)

$ErrorActionPreference = "Stop"
$ToolsDir = Join-Path $PSScriptRoot "tools"
New-Item -ItemType Directory -Force -Path $ToolsDir | Out-Null

Write-Host "=== DiscPortal Tool Setup ===" -ForegroundColor Cyan

# 1. FFmpeg
if (-not $SkipFFmpeg) {
    if (Get-Command ffmpeg.exe -ErrorAction SilentlyContinue) {
        Write-Host "[OK] FFmpeg is already installed on PATH." -ForegroundColor Green
    } elseif (Get-Command winget -ErrorAction SilentlyContinue) {
        Write-Host "[*] Installing FFmpeg via winget..." -ForegroundColor Yellow
        winget install --id Gyan.FFmpeg -e --accept-package-agreements --accept-source-agreements
    } else {
        Write-Host "[!] winget not found. Download FFmpeg manually from https://www.gyan.dev/ffmpeg/builds/" -ForegroundColor Red
    }
}

# 2. MakeMKV
if (-not $SkipMakeMKV) {
    $mkPaths = @(
        "$env:ProgramFiles\MakeMKV\makemkvcon64.exe",
        "${env:ProgramFiles(x86)}\MakeMKV\makemkvcon64.exe"
    )
    if ($mkPaths | Where-Object { Test-Path $_ }) {
        Write-Host "[OK] MakeMKV is already installed." -ForegroundColor Green
    } elseif (Get-Command winget -ErrorAction SilentlyContinue) {
        Write-Host "[*] Installing MakeMKV via winget..." -ForegroundColor Yellow
        winget install --id GuinpinSoft.MakeMKV -e --accept-package-agreements --accept-source-agreements
    } else {
        Write-Host "[!] Download MakeMKV manually from https://www.makemkv.com/download/" -ForegroundColor Red
    }
}

# 3. Redumper (from official superg/redumper GitHub Releases)
if (-not $SkipRedumper) {
    $RedumperExe = Join-Path $ToolsDir "redumper.exe"
    if (Test-Path $RedumperExe) {
        Write-Host "[OK] Redumper already exists at $RedumperExe" -ForegroundColor Green
    } else {
        Write-Host "[*] Fetching latest Redumper Windows release from GitHub (superg/redumper)..." -ForegroundColor Yellow
        $release = Invoke-RestMethod -Uri "https://api.github.com/repos/superg/redumper/releases/latest" -Headers @{ "User-Agent" = "DiscPortal-Setup" }
        $asset = $release.assets | Where-Object { $_.name -match "windows|win64|x64.*\.zip$" } | Select-Object -First 1
        if (-not $asset) {
            $asset = $release.assets | Where-Object { $_.name -match "\.zip$" } | Select-Object -First 1
        }
        if ($asset) {
            $zipPath = Join-Path $ToolsDir $asset.name
            Invoke-WebRequest -Uri $asset.browser_download_url -OutFile $zipPath
            $extractDir = Join-Path $ToolsDir "redumper_extract"
            Expand-Archive -Path $zipPath -DestinationPath $extractDir -Force
            $foundExe = Get-ChildItem -Path $extractDir -Filter "redumper.exe" -Recurse | Select-Object -First 1
            if ($foundExe) {
                Copy-Item $foundExe.FullName -Destination $RedumperExe -Force
                Write-Host "[OK] Installed Redumper to $RedumperExe" -ForegroundColor Green
            } else {
                Write-Host "[!] Could not locate redumper.exe inside $($asset.name)." -ForegroundColor Red
            }
            Remove-Item $zipPath -Force -ErrorAction SilentlyContinue
            Remove-Item $extractDir -Recurse -Force -ErrorAction SilentlyContinue
        } else {
            Write-Host "[!] Could not find a Windows release zip in superg/redumper." -ForegroundColor Red
        }
    }
}

Write-Host "`nSetup complete! Run .\start_portal.bat to launch DiscPortal." -ForegroundColor Cyan
