<#
.SYNOPSIS
    DiscPortal Windows Setup Wizard (GUI by default, or -Headless for CLI).
    Downloads and configures Python venv, MakeMKV, Redumper, FFmpeg, and NAS settings.
    Does NOT include any firmware flashing tools.
#>
param(
    [switch]$Headless,
    [switch]$SkipMakeMKV,
    [switch]$SkipFFmpeg,
    [switch]$SkipRedumper
)

$ErrorActionPreference = "Stop"
$RepoRoot = $PSScriptRoot

function Invoke-DiscPortalInstall {
    param(
        [string]$ToolsDir,
        [string]$NasPath,
        [bool]$InstallVenv,
        [bool]$InstallMakeMKV,
        [bool]$InstallRedumper,
        [bool]$InstallFFmpeg,
        [bool]$InstallKeyDB,
        [bool]$EnglishOnly,
        [bool]$CreateShortcut,
        [scriptblock]$Log = { param($msg) Write-Host $msg }
    )

    New-Item -ItemType Directory -Force -Path $ToolsDir | Out-Null

    if ($InstallVenv) {
        & $Log "[*] Setting up Python virtual environment..."
        $venvPython = Join-Path $RepoRoot ".venv\Scripts\python.exe"
        if (-not (Test-Path $venvPython)) {
            python -m venv (Join-Path $RepoRoot ".venv")
        }
        & (Join-Path $RepoRoot ".venv\Scripts\pip.exe") install -q -r (Join-Path $RepoRoot "requirements.txt")
        & $Log "[OK] Python environment ready."
    }

    if ($InstallFFmpeg) {
        if (Get-Command ffmpeg.exe -ErrorAction SilentlyContinue) {
            & $Log "[OK] FFmpeg is already installed on PATH."
        } elseif (Get-Command winget -ErrorAction SilentlyContinue) {
            & $Log "[*] Installing FFmpeg via winget..."
            winget install --id Gyan.FFmpeg -e --accept-package-agreements --accept-source-agreements
            & $Log "[OK] FFmpeg installed."
        } else {
            & $Log "[!] winget not found. Download FFmpeg from https://www.gyan.dev/ffmpeg/builds/"
        }
    }

    if ($InstallMakeMKV) {
        $mkPaths = @(
            "$env:ProgramFiles\MakeMKV\makemkvcon64.exe",
            "${env:ProgramFiles(x86)}\MakeMKV\makemkvcon64.exe"
        )
        if ($mkPaths | Where-Object { Test-Path $_ }) {
            & $Log "[OK] MakeMKV is already installed."
        } elseif (Get-Command winget -ErrorAction SilentlyContinue) {
            & $Log "[*] Installing MakeMKV via winget..."
            winget install --id GuinpinSoft.MakeMKV -e --accept-package-agreements --accept-source-agreements
            & $Log "[OK] MakeMKV installed."
        } else {
            & $Log "[!] Download MakeMKV manually from https://www.makemkv.com/download/"
        }
    }

    $redumperExe = Join-Path $ToolsDir "redumper.exe"
    if ($InstallRedumper) {
        if (Test-Path $redumperExe) {
            & $Log "[OK] Redumper already exists at $redumperExe"
        } else {
            & $Log "[*] Fetching latest Redumper Windows release (superg/redumper)..."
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
                    Copy-Item $foundExe.FullName -Destination $redumperExe -Force
                    & $Log "[OK] Installed Redumper to $redumperExe"
                } else {
                    & $Log "[!] Could not find redumper.exe inside $($asset.name)."
                }
                Remove-Item $zipPath -Force -ErrorAction SilentlyContinue
                Remove-Item $extractDir -Recurse -Force -ErrorAction SilentlyContinue
            } else {
                & $Log "[!] No Windows zip found in superg/redumper latest release."
            }
        }
    }

    if ($InstallKeyDB) {
        $mkDir = Join-Path $env:USERPROFILE ".MakeMKV"
        New-Item -ItemType Directory -Force -Path $mkDir | Out-Null
        $kdbDest = Join-Path $mkDir "KEYDB.cfg"
        & $Log "[*] Downloading AACS KeyDB (4K UHD volume keys)..."
        $kdbZip = Join-Path $ToolsDir "keydb_eng.zip"
        $kdbExtract = Join-Path $ToolsDir "keydb_extract"
        try {
            Invoke-WebRequest -Uri "http://fvonline-db.bplaced.net/fv_download.php?lang=eng" -OutFile $kdbZip
            Expand-Archive -Path $kdbZip -DestinationPath $kdbExtract -Force
            $kdbFile = Get-ChildItem -Path $kdbExtract -Filter "keydb.cfg" -Recurse | Select-Object -First 1
            if ($kdbFile) {
                Copy-Item $kdbFile.FullName -Destination $kdbDest -Force
                & $Log "[OK] Installed KEYDB.cfg to $kdbDest"
            }
        } catch {
            & $Log "[!] Could not download KEYDB.cfg: $($_.Exception.Message)"
        } finally {
            Remove-Item $kdbZip -Force -ErrorAction SilentlyContinue
            Remove-Item $kdbExtract -Recurse -Force -ErrorAction SilentlyContinue
        }
    }

    # Write initial config.json if not present or update NAS/English settings
    $cfgPath = Join-Path $RepoRoot "config.json"
    $cfgObj = if (Test-Path $cfgPath) {
        Get-Content $cfgPath -Raw | ConvertFrom-Json
    } else {
        [PSCustomObject]@{}
    }
    $cfgObj | Add-Member -NotePropertyName "nas_base_path" -NotePropertyValue $NasPath -Force
    $cfgObj | Add-Member -NotePropertyName "english_only" -NotePropertyValue $EnglishOnly -Force
    if (Test-Path $redumperExe) {
        $cfgObj | Add-Member -NotePropertyName "redumper_path" -NotePropertyValue $redumperExe -Force
    }
    $cfgObj | ConvertTo-Json -Depth 4 | Set-Content -Path $cfgPath -Encoding UTF8
    & $Log "[OK] Saved configuration to config.json (NAS: $NasPath)"

    if ($CreateShortcut) {
        $desktop = [Environment]::GetFolderPath("Desktop")
        $lnkPath = Join-Path $desktop "DiscPortal.lnk"
        $wsh = New-Object -ComObject WScript.Shell
        $sc = $wsh.CreateShortcut($lnkPath)
        $sc.TargetPath = Join-Path $RepoRoot "start_portal.bat"
        $sc.WorkingDirectory = $RepoRoot
        $sc.Save()
        & $Log "[OK] Created Desktop shortcut: DiscPortal.lnk"
    }

    & $Log "=== Setup Complete! Run start_portal.bat to launch DiscPortal. ==="
}

if ($Headless) {
    Invoke-DiscPortalInstall `
        -ToolsDir (Join-Path $RepoRoot "tools") `
        -NasPath "Z:\Media" `
        -InstallVenv $true `
        -InstallMakeMKV (-not $SkipMakeMKV) `
        -InstallRedumper (-not $SkipRedumper) `
        -InstallFFmpeg (-not $SkipFFmpeg) `
        -InstallKeyDB $true `
        -EnglishOnly $true `
        -CreateShortcut $false
    exit 0
}

Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing

$form = New-Object System.Windows.Forms.Form
$form.Text = "DiscPortal Setup Wizard"
$form.Size = New-Object System.Drawing.Size(560, 520)
$form.StartPosition = "CenterScreen"
$form.FormBorderStyle = "FixedDialog"
$form.MaximizeBox = $false

$lblTitle = New-Object System.Windows.Forms.Label
$lblTitle.Text = "DiscPortal — Optical Media & NAS Ripping Installer"
$lblTitle.Font = New-Object System.Drawing.Font("Segoe UI", 12, [System.Drawing.FontStyle]::Bold)
$lblTitle.Location = New-Object System.Drawing.Point(18, 14)
$lblTitle.AutoSize = $true
$form.Controls.Add($lblTitle)

# Tools Directory
$lblTools = New-Object System.Windows.Forms.Label
$lblTools.Text = "Tools Install Folder:"
$lblTools.Location = New-Object System.Drawing.Point(20, 52)
$lblTools.AutoSize = $true
$form.Controls.Add($lblTools)

$txtTools = New-Object System.Windows.Forms.TextBox
$txtTools.Text = Join-Path $RepoRoot "tools"
$txtTools.Location = New-Object System.Drawing.Point(20, 72)
$txtTools.Size = New-Object System.Drawing.Size(415, 24)
$form.Controls.Add($txtTools)

$btnBrowseTools = New-Object System.Windows.Forms.Button
$btnBrowseTools.Text = "Browse..."
$btnBrowseTools.Location = New-Object System.Drawing.Point(445, 71)
$btnBrowseTools.Size = New-Object System.Drawing.Size(80, 25)
$btnBrowseTools.Add_Click({
    $fbd = New-Object System.Windows.Forms.FolderBrowserDialog
    $fbd.SelectedPath = $txtTools.Text
    if ($fbd.ShowDialog() -eq "OK") { $txtTools.Text = $fbd.SelectedPath }
})
$form.Controls.Add($btnBrowseTools)

# NAS Path
$lblNas = New-Object System.Windows.Forms.Label
$lblNas.Text = "NAS / Media Destination Folder (e.g. Z:\Media or \\NAS\Media):"
$lblNas.Location = New-Object System.Drawing.Point(20, 108)
$lblNas.AutoSize = $true
$form.Controls.Add($lblNas)

$txtNas = New-Object System.Windows.Forms.TextBox
$txtNas.Text = "Z:\Media"
$txtNas.Location = New-Object System.Drawing.Point(20, 128)
$txtNas.Size = New-Object System.Drawing.Size(415, 24)
$form.Controls.Add($txtNas)

$btnBrowseNas = New-Object System.Windows.Forms.Button
$btnBrowseNas.Text = "Browse..."
$btnBrowseNas.Location = New-Object System.Drawing.Point(445, 127)
$btnBrowseNas.Size = New-Object System.Drawing.Size(80, 25)
$btnBrowseNas.Add_Click({
    $fbd = New-Object System.Windows.Forms.FolderBrowserDialog
    if ($fbd.ShowDialog() -eq "OK") { $txtNas.Text = $fbd.SelectedPath }
})
$form.Controls.Add($btnBrowseNas)

# Feature Checkboxes
$grpFeatures = New-Object System.Windows.Forms.GroupBox
$grpFeatures.Text = "Select Components & Preferences"
$grpFeatures.Location = New-Object System.Drawing.Point(20, 165)
$grpFeatures.Size = New-Object System.Drawing.Size(505, 160)
$form.Controls.Add($grpFeatures)

$chkVenv = New-Object System.Windows.Forms.CheckBox
$chkVenv.Text = "Python Virtual Environment & DiscPortal Web App"
$chkVenv.Checked = $true
$chkVenv.Location = New-Object System.Drawing.Point(14, 24)
$chkVenv.AutoSize = $true
$grpFeatures.Controls.Add($chkVenv)

$chkMakeMKV = New-Object System.Windows.Forms.CheckBox
$chkMakeMKV.Text = "MakeMKV (4K UHD / Blu-ray / DVD -> Jellyfin MKV)"
$chkMakeMKV.Checked = $true
$chkMakeMKV.Location = New-Object System.Drawing.Point(14, 48)
$chkMakeMKV.AutoSize = $true
$grpFeatures.Controls.Add($chkMakeMKV)

$chkRedumper = New-Object System.Windows.Forms.CheckBox
$chkRedumper.Text = "Redumper (Video Games ISO/BIN+CUE + Sector Validation)"
$chkRedumper.Checked = $true
$chkRedumper.Location = New-Object System.Drawing.Point(14, 72)
$chkRedumper.AutoSize = $true
$grpFeatures.Controls.Add($chkRedumper)

$chkFFmpeg = New-Object System.Windows.Forms.CheckBox
$chkFFmpeg.Text = "FFmpeg (Music CDs -> 320kbps MP3)"
$chkFFmpeg.Checked = $true
$chkFFmpeg.Location = New-Object System.Drawing.Point(14, 96)
$chkFFmpeg.AutoSize = $true
$grpFeatures.Controls.Add($chkFFmpeg)

$chkKeyDB = New-Object System.Windows.Forms.CheckBox
$chkKeyDB.Text = "Download AACS KeyDB (4K UHD volume keys)"
$chkKeyDB.Checked = $true
$chkKeyDB.Location = New-Object System.Drawing.Point(320, 96)
$chkKeyDB.AutoSize = $true
$grpFeatures.Controls.Add($chkKeyDB)

$chkEnglish = New-Object System.Windows.Forms.CheckBox
$chkEnglish.Text = "Filter Movies to English Audio & Subtitles Only"
$chkEnglish.Checked = $true
$chkEnglish.Location = New-Object System.Drawing.Point(14, 120)
$chkEnglish.AutoSize = $true
$grpFeatures.Controls.Add($chkEnglish)

$chkShortcut = New-Object System.Windows.Forms.CheckBox
$chkShortcut.Text = "Create Desktop Shortcut"
$chkShortcut.Checked = $true
$chkShortcut.Location = New-Object System.Drawing.Point(320, 120)
$chkShortcut.AutoSize = $true
$grpFeatures.Controls.Add($chkShortcut)

# Log output
$txtLog = New-Object System.Windows.Forms.TextBox
$txtLog.Multiline = $true
$txtLog.ReadOnly = $true
$txtLog.ScrollBars = "Vertical"
$txtLog.Location = New-Object System.Drawing.Point(20, 336)
$txtLog.Size = New-Object System.Drawing.Size(505, 95)
$form.Controls.Add($txtLog)

# Install Button
$btnInstall = New-Object System.Windows.Forms.Button
$btnInstall.Text = "Install Selected"
$btnInstall.Location = New-Object System.Drawing.Point(395, 442)
$btnInstall.Size = New-Object System.Drawing.Size(130, 32)
$btnInstall.Add_Click({
    $btnInstall.Enabled = $false
    $txtLog.Clear()
    $logger = {
        param($m)
        $txtLog.AppendText("$m`r`n")
        [System.Windows.Forms.Application]::DoEvents()
    }
    try {
        Invoke-DiscPortalInstall `
            -ToolsDir $txtTools.Text `
            -NasPath $txtNas.Text `
            -InstallVenv $chkVenv.Checked `
            -InstallMakeMKV $chkMakeMKV.Checked `
            -InstallRedumper $chkRedumper.Checked `
            -InstallFFmpeg $chkFFmpeg.Checked `
            -InstallKeyDB $chkKeyDB.Checked `
            -EnglishOnly $chkEnglish.Checked `
            -CreateShortcut $chkShortcut.Checked `
            -Log $logger
        [System.Windows.Forms.MessageBox]::Show("DiscPortal setup complete!", "Success", "OK", "Information") | Out-Null
    } catch {
        & $logger "ERROR: $($_.Exception.Message)"
        [System.Windows.Forms.MessageBox]::Show("Setup error: $($_.Exception.Message)", "Error", "OK", "Error") | Out-Null
    } finally {
        $btnInstall.Enabled = $true
    }
})
$form.Controls.Add($btnInstall)

[void]$form.ShowDialog()
