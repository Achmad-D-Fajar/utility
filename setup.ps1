param(
    [string[]]$Apps,
    [switch]$WithWidget,
    [switch]$NoWidget,
    [switch]$NoShortcut,
    [switch]$SkipBuild,
    [string]$Python = ""
)

$ErrorActionPreference = "Stop"
$repoRoot = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $repoRoot

$allApps = @("konvert", "grappost", "bgdel", "kompress", "edit", "extrak", "kyuer")
$labels = @{
    konvert  = "Konvert  - Offline universal file converter (62+ formats, contact sheet, watch folder)"
    grappost = "Grappost - Multi-platform post, video, audio & transcript downloader"
    bgdel    = "BgDel    - Offline AI background remover (BiRefNet / ISNet / U2Net + sticker outline)"
    kompress = "Kompress - Universal offline compressor + upload-limit presets + ZIP/TAR.XZ pack"
    edit     = "Edit     - Offline video, audio, image, PDF editor + Custom Slate / Pas Foto"
    extrak   = "Extrak   - Offline OCR, palette, signature, QR & Whisper extractor"
    kyuer     = "Kyuer     - Offline customizable QR code studio (dots, gradients, logo, SVG, batch CSV)"
}

function Normalize-Apps([string[]]$raw) {
    $result = New-Object System.Collections.Generic.List[string]
    foreach ($entry in $raw) {
        foreach ($part in ($entry -split ",")) {
            $k = $part.Trim().ToLowerInvariant()
            if (-not $k) { continue }
            switch ($k) {
                "0" { return $allApps }
                "all" { return $allApps }
                "1" { $k = "konvert" }
                "2" { $k = "grappost" }
                "3" { $k = "bgdel" }
                "4" { $k = "kompress" }
                "5" { $k = "edit" }
                "6" { $k = "extrak" }
                "7" { $k = "kyuer" }
            }
            if ($allApps -contains $k) {
                if (-not $result.Contains($k)) { $result.Add($k) }
            } else {
                throw "Unknown app '$part'. Valid options: all, $($allApps -join ', ')"
            }
        }
    }
    return $result.ToArray()
}

$selected = @()
$interactive = $false
if (-not $Apps -or $Apps.Count -eq 0) {
    $interactive = $true
    Write-Host ""
    Write-Host "=== Utility Setup ===" -ForegroundColor Cyan
    Write-Host "Choose which app(s) to install:"
    Write-Host "  0 / all : Full Utility Suite (all 7 apps + Desktop Widget)"
    $i = 1
    foreach ($a in $allApps) {
        Write-Host ("  {0}       : {1}" -f $i, $labels[$a])
        $i++
    }
    $choice = Read-Host "Enter choice (e.g. 'all', '2' for Grappost only, or '1,4,5')"
    if (-not $choice) { $choice = "all" }
    $selected = Normalize-Apps @($choice)
} else {
    $selected = Normalize-Apps $Apps
}

if ($selected.Count -eq 0) {
    throw "No apps selected."
}

$isAll = ($selected.Count -eq $allApps.Count)
$enableWidget = $true
if ($NoWidget) {
    $enableWidget = $false
} elseif ($WithWidget) {
    $enableWidget = $true
} elseif (-not $isAll) {
    if ($interactive) {
        $ans = Read-Host "Also enable the Utility Desktop Widget? (y/N)"
        $enableWidget = ($ans -match "^(y|yes)$")
    } else {
        $enableWidget = ($selected.Count -gt 1)
    }
}

Write-Host ""
Write-Host ("Selected apps : {0}" -f ($selected -join ", ")) -ForegroundColor Green
Write-Host ("Desktop Widget: {0}" -f ($(if ($enableWidget) { "Enabled" } else { "Disabled" }))) -ForegroundColor Green

# 1. Locate Python
$pyCmd = $null
if ($Python -and (Test-Path $Python)) {
    $pyCmd = @($Python)
} elseif (Get-Command python -ErrorAction SilentlyContinue) {
    $pyCmd = @("python")
} elseif (Get-Command py -ErrorAction SilentlyContinue) {
    $pyCmd = @("py", "-3")
} else {
    throw "Python 3.10+ not found. Install it first: winget install Python.Python.3.12"
}

# 2. Create venv if missing
$venvDir = Join-Path $repoRoot ".venv"
$venvPy = Join-Path $venvDir "Scripts\python.exe"
if (-not (Test-Path $venvPy)) {
    Write-Host "Creating Python virtual environment at .venv..." -ForegroundColor Cyan
    if ($pyCmd.Count -gt 1) {
        & $pyCmd[0] $pyCmd[1] -m venv $venvDir
    } else {
        & $pyCmd[0] -m venv $venvDir
    }
    if ($LASTEXITCODE -ne 0) { throw "Failed to create virtual environment." }
}

# 3. Install ONLY selected requirements
Write-Host "Installing Python dependencies for: $($selected -join ', ')..." -ForegroundColor Cyan
& $venvPy -m pip install --upgrade pip --quiet
$pipArgs = @("-m", "pip", "install")
$seenReqs = New-Object System.Collections.Generic.HashSet[string]
foreach ($app in $selected) {
    $reqFile = Join-Path $repoRoot "requirements\$app.txt"
    if (Test-Path $reqFile) {
        $pipArgs += @("-r", $reqFile)
    }
}
& $venvPy @pipArgs
if ($LASTEXITCODE -ne 0) { throw "pip install failed." }

# 4. Write apps.json (or remove it for default full suite + widget)
$appsJsonPath = Join-Path $repoRoot "apps.json"
if ($isAll -and $enableWidget) {
    if (Test-Path $appsJsonPath) { Remove-Item $appsJsonPath -Force }
} else {
    @{
        enabled_apps  = $selected
        enable_widget = $enableWidget
    } | ConvertTo-Json | Set-Content -Path $appsJsonPath -Encoding UTF8
    Write-Host "Wrote launch profile to apps.json" -ForegroundColor Cyan
}

# 5. Locate .NET 8 SDK and build
if (-not $SkipBuild) {
    $dotnet = $null
    if (Get-Command dotnet -ErrorAction SilentlyContinue) {
        $dotnet = (Get-Command dotnet).Source
    } elseif (Test-Path "$env:LOCALAPPDATA\Microsoft\dotnet\dotnet.exe") {
        $dotnet = "$env:LOCALAPPDATA\Microsoft\dotnet\dotnet.exe"
    }
    if (-not $dotnet) {
        throw ".NET 8 SDK not found. Install it first: winget install Microsoft.DotNet.SDK.8"
    }
    Write-Host "Building Utility.sln (Release)..." -ForegroundColor Cyan
    & $dotnet build (Join-Path $repoRoot "Utility.sln") --configuration Release --nologo
    if ($LASTEXITCODE -ne 0) { throw "dotnet build failed." }
}

# 6. Create shortcut(s)
if (-not $NoShortcut) {
    $shortcutScript = Join-Path $repoRoot "scripts\create-shortcut.ps1"
    if ($selected.Count -eq 1 -and -not $enableWidget) {
        & $shortcutScript -App $selected[0]
    } else {
        & $shortcutScript
    }
}

Write-Host ""
Write-Host "Setup complete!" -ForegroundColor Green
if ($selected.Count -eq 1 -and -not $enableWidget) {
    $cap = $selected[0].Substring(0,1).ToUpper() + $selected[0].Substring(1)
    if ($selected[0] -eq "bgdel") { $cap = "BgDel" }
    Write-Host "Launch with: .\apps\$cap.bat  (or the Desktop shortcut)"
} else {
    Write-Host "Launch with: .\start.bat  (or the Utility Desktop shortcut)"
}
