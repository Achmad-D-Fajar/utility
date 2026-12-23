param(
    [Parameter(Mandatory = $true)][string[]]$Apps,
    [Parameter(Mandatory = $true)][string]$OutDir,
    [switch]$WithWidget
)

$ErrorActionPreference = "Stop"
$repoRoot = Split-Path -Parent $PSScriptRoot
$allApps = @("konvert", "grappost", "bgdel", "kompress", "edit", "extrak", "kyuer")

$selected = New-Object System.Collections.Generic.List[string]
foreach ($entry in $Apps) {
    foreach ($part in ($entry -split ",")) {
        $k = $part.Trim().ToLowerInvariant()
        if ($k -eq "all") {
            $selected.Clear()
            foreach ($a in $allApps) { $selected.Add($a) }
            break
        }
        if ($allApps -contains $k) {
            if (-not $selected.Contains($k)) { $selected.Add($k) }
        } else {
            throw "Unknown app '$part'. Valid options: all, $($allApps -join ', ')"
        }
    }
}
if ($selected.Count -eq 0) { throw "Select at least one app." }

$target = [System.IO.Path]::GetFullPath($OutDir)
New-Item -ItemType Directory -Force -Path $target | Out-Null

# Helper to copy directory excluding build/cache noise
function Copy-FilteredDir([string]$src, [string]$dst, [string[]]$excludeDirs) {
    New-Item -ItemType Directory -Force -Path $dst | Out-Null
    Get-ChildItem -Path $src -Force | ForEach-Object {
        if ($_.PSIsContainer) {
            if ($excludeDirs -contains $_.Name) { return }
            Copy-FilteredDir $_.FullName (Join-Path $dst $_.Name) $excludeDirs
        } else {
            if ($_.Extension -in @(".pyc", ".pyo", ".user")) { return }
            Copy-Item -Path $_.FullName -Destination (Join-Path $dst $_.Name) -Force
        }
    }
}

# Backend: only __init__.py, cli.py, and selected app folders
$dstBackend = Join-Path $target "backend"
New-Item -ItemType Directory -Force -Path $dstBackend | Out-Null
Copy-Item (Join-Path $repoRoot "backend\__init__.py") $dstBackend -Force
Copy-Item (Join-Path $repoRoot "backend\cli.py") $dstBackend -Force
foreach ($app in $selected) {
    $srcApp = Join-Path $repoRoot "backend\$app"
    if (Test-Path $srcApp) {
        Copy-FilteredDir $srcApp (Join-Path $dstBackend $app) @("__pycache__")
    }
}

# C# WPF shell
Copy-FilteredDir (Join-Path $repoRoot "src\Utility") (Join-Path $target "src\Utility") @("bin", "obj", ".vs")
Copy-Item (Join-Path $repoRoot "Utility.sln") $target -Force
Copy-Item (Join-Path $repoRoot "setup.ps1") $target -Force
Copy-Item (Join-Path $repoRoot "start.bat") $target -Force
if (Test-Path (Join-Path $repoRoot "LICENSE")) {
    Copy-Item (Join-Path $repoRoot "LICENSE") $target -Force
}

$dstScripts = Join-Path $target "scripts"
New-Item -ItemType Directory -Force -Path $dstScripts | Out-Null
Copy-Item (Join-Path $repoRoot "scripts\create-shortcut.ps1") $dstScripts -Force

# Requirements: only selected apps
$dstReqs = Join-Path $target "requirements"
New-Item -ItemType Directory -Force -Path $dstReqs | Out-Null
$rootReqLines = @()
foreach ($app in $selected) {
    $rf = Join-Path $repoRoot "requirements\$app.txt"
    if (Test-Path $rf) {
        Copy-Item $rf $dstReqs -Force
        $rootReqLines += "-r requirements/$app.txt"
    }
}
$rootReqLines -join "`r`n" | Set-Content -Path (Join-Path $target "requirements.txt") -Encoding UTF8

# Pre-configured apps.json
$enableWidget = if ($WithWidget) { $true } else { $selected.Count -gt 1 }
@{
    enabled_apps  = $selected.ToArray()
    enable_widget = $enableWidget
} | ConvertTo-Json | Set-Content -Path (Join-Path $target "apps.json") -Encoding UTF8

Write-Host "Exported [$($selected -join ', ')] to: $target" -ForegroundColor Green
Write-Host "Next steps:"
Write-Host "  cd `"$target`""
Write-Host "  .\setup.ps1 -Apps $($selected -join ',')$(if ($enableWidget) { ' -WithWidget' } else { ' -NoWidget' })"
