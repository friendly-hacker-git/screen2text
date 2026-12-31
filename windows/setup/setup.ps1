# Made with Open Code (AI) for the world
# ============================================================================
# Screen2Text - Setup (runs from the install SFX)
# ============================================================================
# Per-user install (NO admin rights needed): copies the tool into
# %LOCALAPPDATA%\Programs\Screen2Text, puts that folder on the USER Path
# so agents can call "screen2text" from any shell, and registers the
# uninstaller in "Apps & features".
# ============================================================================

$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Windows.Forms

$AppName = 'Screen2Text'
$ExeName = 's2t.cmd'
$ScriptName = 'screen2text.py'
$UninstallExeName = 'Screen2Text_Uninstall.exe'
$installDir = Join-Path $env:LOCALAPPDATA 'Programs\Screen2Text'

$sourceScript = Join-Path $PSScriptRoot $ScriptName
$sourceCmd = Join-Path $PSScriptRoot $ExeName
if (-not (Test-Path -LiteralPath $sourceScript)) {
    throw 'The program file is missing from the install package.'
}

New-Item -ItemType Directory -Path $installDir -Force | Out-Null
Copy-Item -LiteralPath $sourceScript -Destination (Join-Path $installDir $ScriptName) -Force
if (Test-Path -LiteralPath $sourceCmd) {
    Copy-Item -LiteralPath $sourceCmd -Destination (Join-Path $installDir $ExeName) -Force
}
$sourceUninstall = Join-Path $PSScriptRoot $UninstallExeName
$uninstallExe = Join-Path $installDir $UninstallExeName
if (Test-Path -LiteralPath $sourceUninstall) {
    Copy-Item -LiteralPath $sourceUninstall -Destination $uninstallExe -Force
}

# USER Path entry (normal rights, current user only).
$userPath = [Environment]::GetEnvironmentVariable('Path', 'User')
if (-not $userPath) { $userPath = '' }
if (($userPath -split ';') -notcontains $installDir) {
    [Environment]::SetEnvironmentVariable('Path',
        ($userPath.Trim(';') + ';' + $installDir).Trim(';'), 'User')
}

# Registry entry ("Apps & features", per-user).
$regKey = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\Screen2Text'
New-Item -Path $regKey -Force | Out-Null
Set-ItemProperty $regKey -Name DisplayName -Value $AppName
Set-ItemProperty $regKey -Name DisplayVersion -Value '0.1.0'
Set-ItemProperty $regKey -Name Publisher -Value 'Open Code (AI) with @FriendlyHacker'
New-ItemProperty -Path $regKey -Name NoModify -Value 1 -PropertyType DWord -Force | Out-Null
New-ItemProperty -Path $regKey -Name NoRepair -Value 1 -PropertyType DWord -Force | Out-Null
Set-ItemProperty $regKey -Name DisplayIcon -Value (Join-Path $installDir $ScriptName)
if (Test-Path -LiteralPath $uninstallExe) {
    Set-ItemProperty $regKey -Name UninstallString -Value ('"' + $uninstallExe + '"')
}

[Windows.Forms.MessageBox]::Show(
    "Screen2Text has been installed for the current user.`nOpen a NEW terminal and run:  screen2text --help`nRequirements: Python 3 + Pillow  (pip install pillow)",
    $AppName,
    [Windows.Forms.MessageBoxButtons]::OK,
    [Windows.Forms.MessageBoxIcon]::Information) | Out-Null
