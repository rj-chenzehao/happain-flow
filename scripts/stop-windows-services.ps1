# Force mode reclaims the local development ports regardless of ownership.
param([switch]$ForcePorts)

$ErrorActionPreference = 'Stop'
[Console]::InputEncoding = [Text.Encoding]::UTF8
$roots = @(foreach ($line in ([Console]::In.ReadToEnd() -split '\r?\n')) {
    $root = $line.Trim()
    if ($root -match '^/([a-zA-Z])/(.*)$') {
        $root = $Matches[1] + ':/' + $Matches[2]
    }
    if ($root -match '^[a-zA-Z]:[/\\]' -or $root.StartsWith('\\')) {
        $root.Replace('/', '\').TrimEnd('\') + '\'
    }
})
if (!$roots.Count) { throw 'No Windows checkout paths were supplied.' }

$ports = 8001, 3000, 2026, 2027

function Test-CheckoutProcess($process) {
    $command = ' ' + ([string]$process.CommandLine).Replace('/', '\')
    $executable = [string]$process.ExecutablePath
    foreach ($root in $roots) {
        if ($executable.StartsWith($root, [StringComparison]::OrdinalIgnoreCase) -or
            $command.IndexOf(' ' + $root, [StringComparison]::OrdinalIgnoreCase) -ge 0 -or
            $command.IndexOf('"' + $root, [StringComparison]::OrdinalIgnoreCase) -ge 0 -or
            $command.IndexOf("'" + $root, [StringComparison]::OrdinalIgnoreCase) -ge 0) {
            return $true
        }
    }
    return $false
}

function Get-StopTargets($listeners, $processes) {
    $targets = [ordered]@{}
    foreach ($listener in $listeners) {
        $service = switch ($listener.LocalPort) {
            8001 { '^(pythonw?|uvicorn|uv)\.exe$' }
            3000 { '^node\.exe$' }
            default { '^nginx\.exe$' }
        }
        $chain = @()
        $owners = @()
        $listenerPid = [int]$listener.OwningProcess
        $process = $processes[$listenerPid]
        if ($ForcePorts -and $process -and $listenerPid -gt 4) {
            $owners = @($process)
        }
        if ($ForcePorts -and !$process) {
            # Windows can report the exited reloader while its child holds the inherited socket.
            $owners = @($processes.Values | Where-Object { $_.ParentProcessId -eq $listenerPid -and $_.Name -match $service })
        }
        while ($process -and $process.Name -match $service) {
            $chain = @($process) + $chain
            if (Test-CheckoutProcess $process) {
                $owners = $chain
            }
            $parent = $processes[[int]$process.ParentProcessId]
            if (!$parent -or $parent.CreationDate -gt $process.CreationDate) { break }
            $process = $parent
        }
        if ($owners.Count) {
            foreach ($member in $owners) { $targets[[string]$member.ProcessId] = $member }
            Write-Host "  Reclaiming port $($listener.LocalPort) (listener PID $listenerPid)"
        }
    }

    # A Windows listener can report the reloader's PID even after its worker
    # inherits the socket. Include workers of the checkout-owned processes.
    foreach ($target in @($targets.Values)) {
        $pending = @($target)
        while ($pending.Count) {
            $children = @(foreach ($parent in $pending) {
                $processes.Values | Where-Object {
                    $_.ParentProcessId -eq $parent.ProcessId -and $_.CreationDate -ge $parent.CreationDate -and
                    $_.Name -in @('python.exe', 'pythonw.exe', 'uvicorn.exe', 'uv.exe', 'node.exe', 'nginx.exe')
                }
            })
            foreach ($child in $children) { $targets[[string]$child.ProcessId] = $child }
            $pending = $children
        }
    }

    return $targets
}

for ($attempt = 1; $attempt -le 4; $attempt++) {
    $listeners = @(Get-NetTCPConnection -State Listen | Where-Object LocalPort -in $ports)
    if (!$listeners.Count) { exit 0 }

    $processes = @{}
    Get-CimInstance Win32_Process | ForEach-Object { $processes[[int]$_.ProcessId] = $_ }
    $targets = Get-StopTargets $listeners $processes
    foreach ($target in $targets.Values) {
        $idToStop = [int]$target.ProcessId
        $current = Get-Process -Id $idToStop -ErrorAction SilentlyContinue
        if (!$current) { continue }

        try {
            # CIM has microsecond precision and StartTime has 100 ns precision.
            if ([Math]::Abs(($current.StartTime - $target.CreationDate).Ticks) -ge 10) { continue }
            Stop-Process -InputObject $current -Force
            if (!$current.WaitForExit(1000)) { Write-Warning "Waiting for PID $idToStop to stop." }
        } catch {
            if (Get-Process -Id $idToStop -ErrorAction SilentlyContinue) {
                Write-Warning "Could not stop PID $($idToStop): $($_.Exception.Message)"
            }
        }
    }
    if (!$ForcePorts) { exit 0 }
    Start-Sleep -Milliseconds 300
}

$remaining = @(Get-NetTCPConnection -State Listen | Where-Object LocalPort -in $ports)
if ($remaining.Count) {
    $detail = ($remaining | ForEach-Object { "port $($_.LocalPort) (PID $($_.OwningProcess))" } | Sort-Object -Unique) -join ', '
    throw "Could not release $detail."
}
