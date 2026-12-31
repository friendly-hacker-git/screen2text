# Made with Open Code (AI) for the world
# ============================================================================
# Screen2Text - Uninstaller (registered as the UninstallString)
# ============================================================================
# Per-user, no elevation: removes the program folder, the USER Path entry
# and the uninstall registration.
# ============================================================================

$ErrorActionPreference = 'Continue'
Add-Type -AssemblyName System.Windows.Forms

$AppName = 'Screen2Text'
$UninstallSelfName = 'Screen2Text_Uninstall.exe'
$installDir = Join-Path $env:LOCALAPPDATA 'Programs\Screen2Text'

$answer = [Windows.Forms.MessageBox]::Show(
    "Remove $AppName for the current user?",
    $AppName,
    [Windows.Forms.MessageBoxButtons]::YesNo,
    [Windows.Forms.MessageBoxIcon]::Question)
if ($answer -ne [Windows.Forms.DialogResult]::Yes) { exit }

# USER Path entry.
$userPath = [Environment]::GetEnvironmentVariable('Path', 'User')
if ($userPath) {
    $parts = ($userPath -split ';') | Where-Object { $_ -and $_ -ne $installDir }
    [Environment]::SetEnvironmentVariable('Path', ($parts -join ';'), 'User')
}

# Registry entry.
Remove-Item 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\Screen2Text' -ErrorAction SilentlyContinue

# Program folder. The RUNNING uninstaller file itself cannot be deleted
# while it executes - a detached helper with a retry loop removes it after
# this process ends.
if (Test-Path $installDir) {
    Get-ChildItem -LiteralPath $installDir -Force -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -ne $UninstallSelfName } |
        Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
    $self = Join-Path $installDir $UninstallSelfName
    if (Test-Path -LiteralPath $self) {
        $helper = Join-Path $env:TEMP 's2t-uninstall-final.cmd'
        @(
            '@echo off',
            ':R',
            'del /f /q "' + $self + '" >nul 2>&1',
            'if exist "' + $self + '" (timeout /t 2 /nobreak >nul & goto R)',
            'rd /s /q "' + $installDir + '" >nul 2>&1',
            'del "%~f0" >nul 2>&1'
        ) | Set-Content -LiteralPath $helper -Encoding ascii
        Start-Process cmd.exe -WindowStyle Hidden -ArgumentList '/c', $helper
    }
}

[Windows.Forms.MessageBox]::Show(
    "$AppName has been removed.",
    $AppName,
    [Windows.Forms.MessageBoxButtons]::OK,
    [Windows.Forms.MessageBoxIcon]::Information) | Out-Null
