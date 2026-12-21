<#
.SYNOPSIS
    Configures Windows autorun for SteelSeries Sonar Lite Go Host (sonar_host.exe)
    so Sonar runs headless at logon (2 processes, no GGEZ/GG/Engine/Prism/Electron).
#>
param(
    [Parameter(Position=0)]
    [ValidateSet("enable-autorun", "disable-autorun", "restore-gg-autorun", "status")]
    [string]$Action = "status"
)

$ErrorActionPreference = "Stop"
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$HostExe = Join-Path $ScriptDir "sonar_host.exe"
$LogFile = Join-Path $ScriptDir "sonar_host.log"
$HkcuRun = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run"
$HklmRun = "HKLM:\Software\Microsoft\Windows\CurrentVersion\Run"
$HklmApproved = "HKLM:\Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"
$HkcuApproved = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"

function Set-StartupApprovedState {
    param([string]$Path, [string]$Name, [bool]$Enabled)
    if (-not (Test-Path $Path)) {
        try { New-Item -Path $Path -Force | Out-Null } catch { return $false }
    }
    try {
        [byte[]]$bytes = if ($Enabled) { @(2,0,0,0,0,0,0,0,0,0,0,0) } else { @(3,0,0,0,0,0,0,0,0,0,0,0) }
        Set-ItemProperty -Path $Path -Name $Name -Value $bytes -Type Binary -ErrorAction Stop
        return $true
    } catch {
        Write-Host "[!] Could not update $Path\$Name (run PowerShell as Administrator to disable HKLM SteelSeriesGG autorun)." -ForegroundColor Yellow
        return $false
    }
}

switch ($Action) {
    "enable-autorun" {
        if (-not (Test-Path $HostExe)) {
            throw "sonar_host.exe not found at $HostExe. Build it first: cd host; go build -ldflags '-H windowsgui -s -w' -o ..\sonar_host.exe ."
        }
        # Remove legacy Python standalone autorun if present
        Remove-ItemProperty -Path $HkcuRun -Name "SonarStandalone" -ErrorAction SilentlyContinue

        $cmdLine = "`"$HostExe`" -no-ui -kill-gg -log `"$LogFile`""
        Set-ItemProperty -Path $HkcuRun -Name "SonarLiteHost" -Value $cmdLine -Force
        Set-StartupApprovedState -Path $HkcuApproved -Name "SonarLiteHost" -Enabled $true | Out-Null
        $okHklm = Set-StartupApprovedState -Path $HklmApproved -Name "SteelSeriesGG" -Enabled $false
        Set-StartupApprovedState -Path $HkcuApproved -Name "SteelSeriesGG" -Enabled $false | Out-Null

        Write-Host "[+] Enabled headless SonarLiteHost autorun (HKCU): $cmdLine" -ForegroundColor Green
        if ($okHklm) {
            Write-Host "[+] Disabled stock SteelSeriesGG autorun (HKLM StartupApproved)." -ForegroundColor Green
        }
    }
    "disable-autorun" {
        Remove-ItemProperty -Path $HkcuRun -Name "SonarLiteHost" -ErrorAction SilentlyContinue
        Write-Host "[+] Removed SonarLiteHost from HKCU autorun." -ForegroundColor Green
    }
    "restore-gg-autorun" {
        Remove-ItemProperty -Path $HkcuRun -Name "SonarLiteHost" -ErrorAction SilentlyContinue
        Set-StartupApprovedState -Path $HklmApproved -Name "SteelSeriesGG" -Enabled $true | Out-Null
        Set-StartupApprovedState -Path $HkcuApproved -Name "SteelSeriesGG" -Enabled $true | Out-Null
        Write-Host "[+] Restored stock SteelSeriesGG autorun." -ForegroundColor Green
    }
    "status" {
        Write-Host "=== Sonar Lite Go Host Autorun Status ===" -ForegroundColor Cyan
        $val = (Get-ItemProperty -Path $HkcuRun -Name "SonarLiteHost" -ErrorAction SilentlyContinue).SonarLiteHost
        if ($val) {
            Write-Host "[+] SonarLiteHost autorun: ENABLED -> $val" -ForegroundColor Green
        } else {
            Write-Host "[-] SonarLiteHost autorun: disabled" -ForegroundColor Yellow
        }
        $ggRun = (Get-ItemProperty -Path $HklmRun -Name "SteelSeriesGG" -ErrorAction SilentlyContinue).SteelSeriesGG
        $ggApp = (Get-ItemProperty -Path $HklmApproved -Name "SteelSeriesGG" -ErrorAction SilentlyContinue).SteelSeriesGG
        if ($ggRun) {
            $state = if ($ggApp -and $ggApp[0] -eq 3) { "DISABLED (StartupApproved)" } else { "ENABLED" }
            Write-Host "[*] Stock HKLM SteelSeriesGG: $state" -ForegroundColor Gray
        }
        $procs = Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.ProcessName -match 'SteelSeries|Sonar|sonar_host' }
        if ($procs) {
            Write-Host "`nActive processes:" -ForegroundColor Cyan
            $procs | Select-Object Id, ProcessName, @{N='WS_MB';E={[math]::Round($_.WS/1MB,1)}}, @{N='Priv_MB';E={[math]::Round($_.PrivateMemorySize64/1MB,1)}} | Sort-Object WS_MB -Descending | Format-Table -AutoSize
        } else {
            Write-Host "`nNo SteelSeries / Sonar processes currently running." -ForegroundColor Gray
        }
    }
}
