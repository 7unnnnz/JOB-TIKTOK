Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing

$ErrorActionPreference = "Continue"

$LauncherDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$RootDir = Split-Path -Parent $LauncherDir
$BackendDir = Join-Path $RootDir "backend"
$FrontendDir = Join-Path $RootDir "frontend"
$DataDir = Join-Path $RootDir "data"
$LogsDir = Join-Path $DataDir "logs"
$ShellProfileDir = Join-Path $DataDir "app_shell_profile"
$IconPath = Join-Path $LauncherDir "app_icon.ico"

foreach ($d in @($DataDir, (Join-Path $DataDir "profiles"), $LogsDir, (Join-Path $DataDir "screenshots"), (Join-Path $DataDir "backups"), $ShellProfileDir)) {
    if (-not (Test-Path $d)) { New-Item -ItemType Directory -Path $d -Force | Out-Null }
}

function Find-BrowserExe {
    $candidates = @(
        "$env:ProgramFiles\Google\Chrome\Application\chrome.exe",
        "${env:ProgramFiles(x86)}\Google\Chrome\Application\chrome.exe",
        "$env:LocalAppData\Google\Chrome\Application\chrome.exe",
        "${env:ProgramFiles(x86)}\Microsoft\Edge\Application\msedge.exe",
        "$env:ProgramFiles\Microsoft\Edge\Application\msedge.exe"
    )
    foreach ($c in $candidates) {
        if ($c -and (Test-Path $c)) { return $c }
    }
    return $null
}

function Open-AppWindow {
    $browser = Find-BrowserExe
    if ($browser) {
        $argList = "--app=http://127.0.0.1:3000 --user-data-dir=`"$ShellProfileDir`" --window-size=1440,900"
        Start-Process -FilePath $browser -ArgumentList $argList
    } else {
        Start-Process "http://127.0.0.1:3000"
    }
}

# Single-instance check: if already running, just open the App Window and exit
$createdNew = $false
$script:AppMutex = New-Object System.Threading.Mutex($true, "Local\TikTokLocalAutomationTrayMutex", [ref]$createdNew)
if (-not $createdNew) {
    Open-AppWindow
    exit 0
}

$script:BackendProc = $null
$script:FrontendProc = $null
$script:IsRestarting = $false
$script:IsExiting = $false
$script:WatchdogRestarts = 0
$script:LastWatchdogRestart = [DateTime]::MinValue

function Rotate-LogFile([string]$LogPath, [int64]$MaxBytes = 10485760, [int]$KeepBackups = 5) {
    try {
        if (-not (Test-Path $LogPath)) { return }
        $fi = Get-Item $LogPath -ErrorAction SilentlyContinue
        if ($null -eq $fi -or $fi.Length -lt $MaxBytes) { return }

        for ($i = $KeepBackups; $i -ge 1; $i--) {
            $oldPath = "$LogPath.$i"
            $nextPath = "$LogPath.$($i + 1)"
            if (Test-Path $oldPath) {
                if ($i -eq $KeepBackups) {
                    Remove-Item $oldPath -Force -ErrorAction SilentlyContinue
                } else {
                    Move-Item $oldPath $nextPath -Force -ErrorAction SilentlyContinue
                }
            }
        }
        Move-Item $LogPath "$LogPath.1" -Force -ErrorAction SilentlyContinue
    } catch {}
}

function Stop-ProcessTreeGraceful([int]$ProcId) {
    if ($ProcId -le 0) { return }
    try {
        # Graceful close attempt first (lets FastAPI lifespan close browsers/WAL cleanly)
        $procObj = Get-Process -Id $ProcId -ErrorAction SilentlyContinue
        if ($procObj) {
            try { $procObj.CloseMainWindow() | Out-Null } catch {}
            $psiSoft = New-Object System.Diagnostics.ProcessStartInfo
            $psiSoft.FileName = "taskkill.exe"
            $psiSoft.Arguments = "/PID $ProcId /T"
            $psiSoft.CreateNoWindow = $true
            $psiSoft.UseShellExecute = $false
            $ps = [System.Diagnostics.Process]::Start($psiSoft)
            $ps.WaitForExit(3500) | Out-Null
        }
        if (Get-Process -Id $ProcId -ErrorAction SilentlyContinue) {
            $psi = New-Object System.Diagnostics.ProcessStartInfo
            $psi.FileName = "taskkill.exe"
            $psi.Arguments = "/PID $ProcId /T /F"
            $psi.CreateNoWindow = $true
            $psi.UseShellExecute = $false
            $p = [System.Diagnostics.Process]::Start($psi)
            $p.WaitForExit(5000) | Out-Null
        }
    } catch {}
}

function Stop-OwnedPortListener([int]$Port) {
    # Only kill listeners whose command line belongs to THIS JOB-TIKTOK workspace (never kill unrelated apps)
    try {
        $conns = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
        foreach ($conn in $conns) {
            if ($conn.OwningProcess -gt 0) {
                $cim = Get-CimInstance Win32_Process -Filter "ProcessId = $($conn.OwningProcess)" -ErrorAction SilentlyContinue
                $cmd = if ($cim) { [string]$cim.CommandLine } else { "" }
                $isOurs = ($cmd -like "*$RootDir*") -or ($cmd -like "*JOB-TIKTOK*") -or ($cmd -like "*run.py*") -or ($cmd -like "*next*start*")
                if ($isOurs) {
                    Stop-ProcessTreeGraceful -ProcId $conn.OwningProcess
                }
            }
        }
    } catch {}
}

function Stop-AllServices {
    if ($script:BackendProc -and -not $script:BackendProc.HasExited) {
        Stop-ProcessTreeGraceful -ProcId $script:BackendProc.Id
    }
    if ($script:FrontendProc -and -not $script:FrontendProc.HasExited) {
        Stop-ProcessTreeGraceful -ProcId $script:FrontendProc.Id
    }
    Stop-OwnedPortListener -Port 8001
    Stop-OwnedPortListener -Port 3000
    $script:BackendProc = $null
    $script:FrontendProc = $null
}

function Run-HiddenCommand([string]$FileName, [string]$Arguments, [string]$WorkDir, [hashtable]$EnvVars = @{}) {
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $FileName
    $psi.Arguments = $Arguments
    $psi.WorkingDirectory = $WorkDir
    $psi.CreateNoWindow = $true
    $psi.UseShellExecute = $false
    foreach ($k in $EnvVars.Keys) {
        $psi.EnvironmentVariables[$k] = $EnvVars[$k]
    }
    $p = [System.Diagnostics.Process]::Start($psi)
    $p.WaitForExit()
    return $p.ExitCode
}

function Start-HiddenService([string]$FileName, [string]$Arguments, [string]$WorkDir, [string]$LogFile, [hashtable]$EnvVars = @{}) {
    Rotate-LogFile -LogPath $LogFile
    $cmdLine = "/c `"$FileName $Arguments >> `"$LogFile`" 2>&1`""
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = "cmd.exe"
    $psi.Arguments = $cmdLine
    $psi.WorkingDirectory = $WorkDir
    $psi.CreateNoWindow = $true
    $psi.UseShellExecute = $false
    foreach ($k in $EnvVars.Keys) {
        $psi.EnvironmentVariables[$k] = $EnvVars[$k]
    }
    return [System.Diagnostics.Process]::Start($psi)
}

function Test-FrontendNeedsBuild {
    $buildIdFile = Join-Path $FrontendDir ".next\BUILD_ID"
    if (-not (Test-Path $buildIdFile)) { return $true }
    $buildTime = (Get-Item $buildIdFile).LastWriteTime
    $watchFiles = @(
        (Join-Path $FrontendDir "package.json"),
        (Join-Path $FrontendDir "next.config.mjs"),
        (Join-Path $FrontendDir "tsconfig.json"),
        (Join-Path $FrontendDir "tailwind.config.ts"),
        (Join-Path $FrontendDir "tailwind.config.js")
    )
    foreach ($wf in $watchFiles) {
        if ((Test-Path $wf) -and ((Get-Item $wf).LastWriteTime -gt $buildTime)) { return $true }
    }
    $newerSrc = Get-ChildItem -Path (Join-Path $FrontendDir "src") -Recurse -File -ErrorAction SilentlyContinue |
        Where-Object { $_.LastWriteTime -gt $buildTime } |
        Select-Object -First 1
    return ($null -ne $newerSrc)
}

function Test-PortListening([int]$Port) {
    try {
        $client = New-Object System.Net.Sockets.TcpClient
        $iar = $client.BeginConnect("127.0.0.1", $Port, $null, $null)
        if ($iar.AsyncWaitHandle.WaitOne(350)) {
            $client.EndConnect($iar)
            $client.Close()
            return $true
        }
        $client.Close()
    } catch {}
    return $false
}

function Wait-ForPort([int]$Port, [int]$TimeoutSec = 30) {
    $deadline = (Get-Date).AddSeconds($TimeoutSec)
    while ((Get-Date) -lt $deadline) {
        if (Test-PortListening -Port $Port) { return $true }
        Start-Sleep -Milliseconds 400
    }
    return $false
}

function Start-BackendOnly {
    $beLog = Join-Path $LogsDir "backend_service.log"
    $script:BackendProc = Start-HiddenService -FileName "python.exe" -Arguments "run.py" -WorkDir $BackendDir -LogFile $beLog -EnvVars @{
        "PYTHONPATH"       = $BackendDir
        "APP_NO_RELOAD"    = "1"
        "PYTHONUTF8"       = "1"
        "PYTHONIOENCODING" = "utf-8"
    }
    return (Wait-ForPort -Port 8001 -TimeoutSec 25)
}

function Start-FrontendOnly {
    $feLog = Join-Path $LogsDir "frontend_service.log"
    $script:FrontendProc = Start-HiddenService -FileName "npm.cmd" -Arguments "run start" -WorkDir $FrontendDir -LogFile $feLog -EnvVars @{
        "NODE_ENV" = "production"
    }
    return (Wait-ForPort -Port 3000 -TimeoutSec 25)
}

function Start-AllServices([bool]$ForceBuild = $false) {
    $script:IsRestarting = $true
    try {
        Stop-AllServices

        if ($ForceBuild -or (Test-FrontendNeedsBuild)) {
            $script:TrayIcon.ShowBalloonTip(3000, "TikTok Automation", "Đang cập nhật & build giao diện mới...", [System.Windows.Forms.ToolTipIcon]::Info)
            $buildLog = Join-Path $LogsDir "frontend_build.log"
            Rotate-LogFile -LogPath $buildLog
            $buildCode = Run-HiddenCommand -FileName "cmd.exe" -Arguments "/c `"npm.cmd run build > `"$buildLog`" 2>&1`"" -WorkDir $FrontendDir
            if ($buildCode -ne 0) {
                $script:TrayIcon.ShowBalloonTip(5000, "TikTok Automation - Lỗi Build", "Build Frontend thất bại (code=$buildCode). Kiểm tra frontend_build.log!", [System.Windows.Forms.ToolTipIcon]::Error)
                return $false
            }
        }

        # Alembic DB sync with UTF-8 env & exit code check
        $alembicLog = Join-Path $LogsDir "alembic_sync.log"
        $alembicCode = Run-HiddenCommand -FileName "cmd.exe" -Arguments "/c `"python.exe -m alembic upgrade head > `"$alembicLog`" 2>&1`"" -WorkDir $BackendDir -EnvVars @{
            "PYTHONPATH"       = $BackendDir
            "PYTHONUTF8"       = "1"
            "PYTHONIOENCODING" = "utf-8"
        }
        if ($alembicCode -ne 0) {
            $script:TrayIcon.ShowBalloonTip(4000, "TikTok Automation - Cảnh báo DB", "Alembic upgrade kết thúc với mã $alembicCode (xem alembic_sync.log).", [System.Windows.Forms.ToolTipIcon]::Warning)
        }

        $beOk = Start-BackendOnly
        $feOk = Start-FrontendOnly
        if (-not $beOk -or -not $feOk) {
            $msg = "Không thể khởi động: " + ($(if (-not $beOk) { "Backend(8001) " } else { "" })) + ($(if (-not $feOk) { "Frontend(3000)" } else { "" }))
            $script:TrayIcon.ShowBalloonTip(5000, "TikTok Automation - Lỗi Khởi Động", $msg, [System.Windows.Forms.ToolTipIcon]::Error)
            return $false
        }
        return $true
    } finally {
        $script:IsRestarting = $false
    }
}

# Build System Tray UI
$script:TrayIcon = New-Object System.Windows.Forms.NotifyIcon
if (Test-Path $IconPath) {
    $script:TrayIcon.Icon = New-Object System.Drawing.Icon($IconPath)
} else {
    $script:TrayIcon.Icon = [System.Drawing.SystemIcons]::Application
}
$script:TrayIcon.Text = "TikTok Local Automation"
$script:TrayIcon.Visible = $true

$Menu = New-Object System.Windows.Forms.ContextMenuStrip

$ItemOpen = New-Object System.Windows.Forms.ToolStripMenuItem("Mở Ứng Dụng (Dashboard)")
$ItemOpen.Font = New-Object System.Drawing.Font($ItemOpen.Font, [System.Drawing.FontStyle]::Bold)
$ItemOpen.Add_Click({ Open-AppWindow })

$ItemUpdate = New-Object System.Windows.Forms.ToolStripMenuItem("Cập nhật && Khởi động lại")
$ItemUpdate.Add_Click({
    if ($script:IsRestarting) { return }
    $ItemUpdate.Enabled = $false
    # Use WinForms DoEvents-friendly timer dispatch so UI remains responsive
    $restartTimer = New-Object System.Windows.Forms.Timer
    $restartTimer.Interval = 50
    $restartTimer.Add_Tick({
        $restartTimer.Stop()
        $restartTimer.Dispose()
        $ok = Start-AllServices -ForceBuild $true
        if ($ok) {
            $script:TrayIcon.ShowBalloonTip(2500, "TikTok Automation", "Đã cập nhật & khởi động lại thành công!", [System.Windows.Forms.ToolTipIcon]::Info)
            Open-AppWindow
        }
        $ItemUpdate.Enabled = $true
    })
    $restartTimer.Start()
})

$ItemLogs = New-Object System.Windows.Forms.ToolStripMenuItem("Xem Log hệ thống")
$ItemLogs.Add_Click({
    $logFile = Join-Path $LogsDir "system.log"
    if (Test-Path $logFile) {
        Start-Process "notepad.exe" -ArgumentList "`"$logFile`""
    } else {
        Start-Process "explorer.exe" -ArgumentList "`"$LogsDir`""
    }
})

$ItemFolder = New-Object System.Windows.Forms.ToolStripMenuItem("Mở thư mục dự án")
$ItemFolder.Add_Click({ Start-Process "explorer.exe" -ArgumentList "`"$RootDir`"" })

$ItemExit = New-Object System.Windows.Forms.ToolStripMenuItem("Thoát hoàn toàn")
$ItemExit.Add_Click({
    $script:IsExiting = $true
    if ($script:WatchdogTimer) {
        $script:WatchdogTimer.Stop()
        $script:WatchdogTimer.Dispose()
    }
    $script:TrayIcon.Visible = $false
    Stop-AllServices
    $script:TrayIcon.Dispose()
    try {
        if ($script:AppMutex) {
            $script:AppMutex.ReleaseMutex()
            $script:AppMutex.Dispose()
        }
    } catch {}
    [System.Windows.Forms.Application]::Exit()
})

$Menu.Items.Add($ItemOpen) | Out-Null
$Menu.Items.Add($ItemUpdate) | Out-Null
$Menu.Items.Add((New-Object System.Windows.Forms.ToolStripSeparator)) | Out-Null
$Menu.Items.Add($ItemLogs) | Out-Null
$Menu.Items.Add($ItemFolder) | Out-Null
$Menu.Items.Add((New-Object System.Windows.Forms.ToolStripSeparator)) | Out-Null
$Menu.Items.Add($ItemExit) | Out-Null

$script:TrayIcon.ContextMenuStrip = $Menu
$script:TrayIcon.Add_DoubleClick({ Open-AppWindow })

# 24/7 Health Watchdog (30s interval, max 5 auto-restarts per 15 minutes to prevent crash loops)
$script:WatchdogTimer = New-Object System.Windows.Forms.Timer
$script:WatchdogTimer.Interval = 30000
$script:WatchdogTimer.Add_Tick({
    if ($script:IsRestarting -or $script:IsExiting) { return }
    $now = Get-Date
    if (($now - $script:LastWatchdogRestart).TotalMinutes -gt 15) {
        $script:WatchdogRestarts = 0
    }
    if ($script:WatchdogRestarts -ge 5) { return }

    if (-not (Test-PortListening -Port 8001)) {
        $script:WatchdogRestarts++
        $script:LastWatchdogRestart = $now
        $script:TrayIcon.ShowBalloonTip(3000, "TikTok Watchdog", "Phát hiện Backend (8001) ngưng phản hồi — đang tự khởi động lại...", [System.Windows.Forms.ToolTipIcon]::Warning)
        Stop-OwnedPortListener -Port 8001
        Start-BackendOnly | Out-Null
    }
    if (-not (Test-PortListening -Port 3000)) {
        $script:WatchdogRestarts++
        $script:LastWatchdogRestart = $now
        $script:TrayIcon.ShowBalloonTip(3000, "TikTok Watchdog", "Phát hiện Frontend (3000) ngưng phản hồi — đang tự khởi động lại...", [System.Windows.Forms.ToolTipIcon]::Warning)
        Stop-OwnedPortListener -Port 3000
        Start-FrontendOnly | Out-Null
    }
})

# Initial boot
$script:TrayIcon.ShowBalloonTip(2000, "TikTok Automation", "Đang khởi động ngầm hệ thống...", [System.Windows.Forms.ToolTipIcon]::Info)
$bootOk = Start-AllServices -ForceBuild $false
if ($bootOk) {
    Open-AppWindow
    $script:TrayIcon.ShowBalloonTip(2500, "TikTok Automation", "Ứng dụng đã sẵn sàng (chạy ngầm 24/7 ở khay hệ thống).", [System.Windows.Forms.ToolTipIcon]::Info)
}
$script:WatchdogTimer.Start()

# Run message loop until Exit is clicked
$appContext = New-Object System.Windows.Forms.ApplicationContext
[System.Windows.Forms.Application]::Run($appContext)
