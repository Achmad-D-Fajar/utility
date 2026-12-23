param(
    [string]$App = "",
    [switch]$SkipStartMenu
)

$repoRoot = Split-Path -Parent $PSScriptRoot
$exePath = Join-Path $repoRoot "src\Utility\bin\Release\net8.0-windows10.0.19041.0\Utility.exe"

if (-not (Test-Path $exePath)) {
    throw "Could not find built executable at $exePath. Run setup.ps1 or build Utility.sln in Release mode first."
}

$meta = @{
    konvert  = @{ Name = "Konvert";  Desc = "Konvert — Offline universal file converter";                    Icon = "konvert.ico" }
    grappost = @{ Name = "Grappost"; Desc = "Grappost — Multi-platform post & media downloader";          Icon = "grappost.ico" }
    bgdel    = @{ Name = "BgDel";    Desc = "BgDel — Offline AI background remover";                      Icon = "bgdel.ico" }
    kompress = @{ Name = "Kompress"; Desc = "Kompress — Universal offline compressor";                    Icon = "kompress.ico" }
    edit     = @{ Name = "Edit";     Desc = "Edit — Offline video, audio, image & PDF editor";            Icon = "edit.ico" }
    extrak   = @{ Name = "Extrak";   Desc = "Extrak — Offline OCR, palette, signature, QR & Whisper";     Icon = "extrak.ico" }
    kyuer     = @{ Name = "Kyuer";     Desc = "Kyuer — Offline customizable QR code studio";                 Icon = "kyuer.ico" }
}

$appKey = $App.Trim().ToLowerInvariant()
if ($appKey -and -not $meta.ContainsKey($appKey)) {
    throw "Unknown app '$App'. Valid values: $($meta.Keys -join ', ')"
}

if ($appKey) {
    $info = $meta[$appKey]
    $linkName = "$($info.Name).lnk"
    $argsStr = "--only $appKey"
    $desc = $info.Desc
    $icoFile = Join-Path $repoRoot "src\Utility\Assets\$($info.Icon)"
    $iconLoc = if (Test-Path $icoFile) { "$icoFile,0" } else { "$exePath,0" }
} else {
    $linkName = "Utility.lnk"
    $argsStr = ""
    $desc = "Utility (Konvert · Grappost · BgDel · Kompress · Edit · Extrak · Kyuer)"
    $iconLoc = "$exePath,0"
}

$shell = New-Object -ComObject WScript.Shell
$workingDir = Split-Path -Parent $exePath

$desktopPath = [Environment]::GetFolderPath("Desktop")
$desktopShortcutPath = Join-Path $desktopPath $linkName
$desktopShortcut = $shell.CreateShortcut($desktopShortcutPath)
$desktopShortcut.TargetPath = $exePath
$desktopShortcut.Arguments = $argsStr
$desktopShortcut.WorkingDirectory = $workingDir
$desktopShortcut.IconLocation = $iconLoc
$desktopShortcut.Description = $desc
$desktopShortcut.Save()
Write-Output "Created Desktop shortcut: $desktopShortcutPath"

if (-not $SkipStartMenu) {
    $programsPath = [Environment]::GetFolderPath("Programs")
    $startShortcutPath = Join-Path $programsPath $linkName
    $startShortcut = $shell.CreateShortcut($startShortcutPath)
    $startShortcut.TargetPath = $exePath
    $startShortcut.Arguments = $argsStr
    $startShortcut.WorkingDirectory = $workingDir
    $startShortcut.IconLocation = $iconLoc
    $startShortcut.Description = $desc
    $startShortcut.Save()
    Write-Output "Created Start Menu shortcut: $startShortcutPath"
}
