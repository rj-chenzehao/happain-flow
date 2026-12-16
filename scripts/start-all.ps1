# Restart the two local development services in the current console.
[CmdletBinding()]
param(
    [ValidateRange(1, 65535)][int]$BackendPort = 8001,
    [ValidateRange(1, 65535)][int]$FrontendPort = 3001,
    [ValidateRange(1, 3600)][int]$StartupTimeout = 120,
    [switch]$Stop,
    [switch]$Prepare
)

$ErrorActionPreference = 'Stop'
if (!$Stop -and !$Prepare) {
    & (Join-Path $PSScriptRoot 'run-local-service.ps1') all $BackendPort $FrontendPort $StartupTimeout
    exit $LASTEXITCODE
}

$root = (Get-Item -LiteralPath (Join-Path $PSScriptRoot '..')).FullName
$launcherPath = [regex]::Escape((Join-Path $PSScriptRoot 'dev.py'))

function Get-LocalListeners {
    Get-NetTCPConnection -State Listen -ErrorAction Stop
}

function Get-ServiceProcess($process, $processes) {
    $owner = $null
    while ($process -and $process.ProcessId -gt 4) {
        $command = ([string]$process.CommandLine).Replace('/', '\')
        # Identify the runtime before following older relative dev.py invocations.
        $backend = $process.Name -in 'python.exe', 'uvicorn.exe' -and
            $command -match $backendPattern -and $command -match '\sapp\.gateway\.app:app(?:\s|$)'
        $frontend = $process.Name -eq 'node.exe' -and $command -match $frontendPattern
        $launcher = $process.Name -eq 'python.exe' -and
            ($command -match $launcherPattern -or ($owner -and $command -match $relativeLauncherPattern))
        $window = $owner -and $process.Name -in 'pwsh.exe', 'powershell.exe' -and
            $command -match $windowPattern
        if ($backend -or $frontend -or $launcher -or $window) { $owner = $process }

        $parent = $processes[[int]$process.ParentProcessId]
        if (!$parent -or $parent.ProcessId -eq $process.ProcessId -or $parent.CreationDate -gt $process.CreationDate) { break }
        $process = $parent
    }
    $owner
}

if ($BackendPort -eq $FrontendPort) { throw 'The backend and frontend must use different ports.' }
if (!$Stop) {
    $null = Get-Command uv.exe, node.exe -CommandType Application
    if (!(Test-Path -LiteralPath (Join-Path $root 'frontend/node_modules/next/dist/bin/next'))) {
        throw 'Frontend dependencies are missing. Run pnpm install in frontend first.'
    }
}

$backendDirectory = (Join-Path $root 'backend') + [IO.Path]::DirectorySeparatorChar
$frontendModules = (Join-Path $root 'frontend/node_modules') + [IO.Path]::DirectorySeparatorChar
$backendPattern = '(?:^|[\s"])' + [regex]::Escape($backendDirectory) + '[^"\r\n]*[\\]uvicorn\.exe(?:"|\s|$)'
$frontendPattern = '(?:^|[\s"])' + [regex]::Escape($frontendModules) + '[^"\r\n]*[\\]next[\\]dist[\\](?:bin[\\]next|server[\\]lib[\\]start-server\.js)(?:"|\s|$)'
$launcherPattern = '(?:^|[\s"])' + $launcherPath + '"?\s+(?:all|backend|frontend)(?:\s|$)'
$relativeLauncherPattern = '\s"?scripts[\\]dev\.py"?\s+(?:all|backend|frontend)(?:\s|$)'
$windowPattern = '\s-File\s+"?' + [regex]::Escape($PSScriptRoot + '\') + 'start-(?:backend|frontend)\.ps1"?(?:\s|$)'

$listeners = @(Get-LocalListeners)
$processes = @{}
Get-CimInstance Win32_Process | ForEach-Object { $processes[[int]$_.ProcessId] = $_ }
$ancestors = @{}
for ($process = $processes[$PID]; $process -and $process.ProcessId -gt 4; $process = $parent) {
    $ancestors[[int]$process.ProcessId] = $true
    $parent = $processes[[int]$process.ParentProcessId]
    if (!$parent -or $ancestors.ContainsKey([int]$parent.ProcessId) -or $parent.CreationDate -gt $process.CreationDate) { break }
}
$targets = @{}
foreach ($listener in $listeners) {
    $owner = Get-ServiceProcess $processes[[int]$listener.OwningProcess] $processes
    if ($owner) {
        $targets[[int]$owner.ProcessId] = $owner
    } elseif (!$Stop -and $listener.LocalPort -in $BackendPort, $FrontendPort) {
        throw "Port $($listener.LocalPort) is in use by process $($listener.OwningProcess). Choose another port or close that application."
    }
}

# A service can still be starting when it has no open listening socket yet.
foreach ($process in $processes.Values) {
    if ($process.Name -ne 'python.exe' -or $ancestors.ContainsKey([int]$process.ProcessId)) { continue }
    if (([string]$process.CommandLine).Replace('/', [string][IO.Path]::DirectorySeparatorChar) -notmatch $launcherPattern) { continue }
    $owner = Get-ServiceProcess $process $processes
    $targets[[int]$owner.ProcessId] = $owner
}

foreach ($owner in $targets.Values) {
    $current = Get-CimInstance Win32_Process -Filter "ProcessId=$($owner.ProcessId)"
    if (!$current -or $current.CreationDate -ne $owner.CreationDate) { continue }
    Write-Host "Stopping Happain Flow process tree $($owner.ProcessId)"
    & taskkill.exe /PID $owner.ProcessId /T /F | Out-Null
    if ($LASTEXITCODE -ne 0 -and (Get-Process -Id $owner.ProcessId -ErrorAction SilentlyContinue)) {
        throw "Could not stop process $($owner.ProcessId)."
    }
}
if ($Stop) { return }

$deadline = [DateTime]::UtcNow.AddSeconds(10)
do {
    $occupied = @(Get-LocalListeners | Where-Object LocalPort -In $BackendPort, $FrontendPort)
    if (!$occupied.Count) { break }
    Start-Sleep -Milliseconds 250
} while ([DateTime]::UtcNow -lt $deadline)
if ($occupied.Count) { throw "Ports still in use: $($occupied.LocalPort -join ', ')." }
