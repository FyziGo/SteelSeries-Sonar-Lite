<#
.SYNOPSIS
    Configures Windows autorun for SteelSeries Sonar Standalone
    WITHOUT modifying SteelSeries GG SQLite databases (ggez.db / database.db).
#>
param(
    [Parameter(Position=0)]
    [ValidateSet("enable-autorun", "disable-autorun", "restore-gg-autorun", "status")]
    [string]$Action = "status"
)

$ErrorActionPreference = "Stop"
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$PyScript = Join-Path $ScriptDir "sonar_standalone.py"
$HkcuRun = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run"
$HklmApproved = "HKLM:\Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"
$HkcuApproved = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"

function Find-PythonW {
    $cmd = Get-Command pythonw -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    $cmd2 = Get-Command python -ErrorAction SilentlyContinue
    if ($cmd2) { return $cmd2.Source }
    throw "Python not found on PATH."
}

function Set-StartupApprovedState {
    param([string]$Path, [string]$Name, [bool]$Enabled)
    if (-not (Test-Path $Path)) { return }
    try {
        [byte[]]$bytes = if ($Enabled) { @(2,0,0,0,0,0,0,0,0,0,0,0) } else { @(3,0,0,0,0,0,0,0,0,0,0,0) }
        Set-ItemProperty -Path $Path -Name $Name -Value $bytes -Type Binary -ErrorAction Stop
    } catch {
        Write-Host "[!] Could not update $Path\$Name (run as Admin if needed)." -ForegroundColor Yellow
    }
}

switch ($Action) {
    "enable-autorun" {
        $py = Find-PythonW
        $cmdLine = "`"$py`" `"$PyScript`" --no-ui --kill-gg --quiet"
        Set-ItemProperty -Path $HkcuRun -Name "SonarStandalone" -Value $cmdLine -Force
        Set-StartupApprovedState -Path $HkcuApproved -Name "SonarStandalone" -Enabled $true
        # Disable stock SteelSeries GG autorun cleanly (without editing GG DBs!)
        Set-StartupApprovedState -Path $HklmApproved -Name "SteelSeriesGG" -Enabled $false
        Set-StartupApprovedState -Path $HkcuApproved -Name "SteelSeriesGG" -Enabled $false
        Write-Host "[+] Enabled headless Sonar Standalone autorun (HKCU)." -ForegroundColor Green
        Write-Host "[*] Note: Run as Administrator to disable HKLM SteelSeriesGG autorun if it is still enabled." -ForegroundColor Gray
    }
    "disable-autorun" {
        Remove-ItemProperty -Path $HkcuRun -Name "SonarStandalone" -ErrorAction SilentlyContinue
        Write-Host "[+] Removed SonarStandalone from HKCU autorun." -ForegroundColor Green
    }
    "restore-gg-autorun" {
        Remove-ItemProperty -Path $HkcuRun -Name "SonarStandalone" -ErrorAction SilentlyContinue
        Set-StartupApprovedState -Path $HklmApproved -Name "SteelSeriesGG" -Enabled $true
        Set-StartupApprovedState -Path $HkcuApproved -Name "SteelSeriesGG" -Enabled $true
        Write-Host "[+] Restored stock SteelSeriesGG autorun." -ForegroundColor Green
    }
    "status" {
        Write-Host "=== Sonar Standalone Autorun Status ===" -ForegroundColor Cyan
        $val = (Get-ItemProperty -Path $HkcuRun -Name "SonarStandalone" -ErrorAction SilentlyContinue).SonarStandalone
        if ($val) {
            Write-Host "[+] SonarStandalone autorun: ENABLED -> $val" -ForegroundColor Green
        } else {
            Write-Host "[-] SonarStandalone autorun: disabled" -ForegroundColor Yellow
        }
        $procs = Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.ProcessName -match 'SteelSeries|Sonar' }
        if ($procs) {
            Write-Host "`nActive SteelSeries processes:" -ForegroundColor Cyan
            $procs | Select-Object Id, ProcessName, @{N='RAM_MB';E={[math]::Round($_.WorkingSet64/1MB,1)}} | Format-Table -AutoSize
        } else {
            Write-Host "`nNo SteelSeries processes currently running." -ForegroundColor Gray
        }
    }
}
