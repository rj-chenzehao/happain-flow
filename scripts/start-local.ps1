# Run the local Happain Flow stack from Windows PowerShell.
[CmdletBinding(DefaultParameterSetName = 'Start')]
param(
    [Parameter(ParameterSetName = 'Start')]
    [Parameter(ParameterSetName = 'Production')]
    [switch]$SkipInstall,

    [Parameter(Mandatory, ParameterSetName = 'Production')]
    [switch]$Production,

    [Parameter(ParameterSetName = 'Production')]
    [switch]$SkipFrontendBuild,

    [Parameter(Mandatory, ParameterSetName = 'NginxOnly')]
    [switch]$NginxOnly,

    [Parameter(Mandatory, ParameterSetName = 'Stop')]
    [switch]$Stop
)

$ErrorActionPreference = 'Stop'
$make = Get-Command make -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
if (!$make) {
    # A desktop launcher can inherit PATH from before Make was installed.
    foreach ($scope in 'Machine', 'User') {
        $savedPath = [Environment]::GetEnvironmentVariable('Path', $scope)
        foreach ($directory in $savedPath -split [IO.Path]::PathSeparator) {
            if ([string]::IsNullOrWhiteSpace($directory)) { continue }
            $expandedDirectory = [Environment]::ExpandEnvironmentVariables($directory.Trim().Trim('"'))
            $candidate = Join-Path -Path $expandedDirectory -ChildPath 'make.exe' -ErrorAction SilentlyContinue
            if (!$candidate) { continue }
            $make = Get-Command -Name $candidate -CommandType Application -ErrorAction SilentlyContinue
            if ($make) { break }
        }
        if ($make) { break }
    }
}
if (!$make) { throw 'GNU Make is required. Install it and add make.exe to PATH.' }

[string[]]$makeArguments = switch ($PSCmdlet.ParameterSetName) {
    'Production' { 'start-daemon' }
    'NginxOnly' { 'nginx' }
    'Stop' { 'stop' }
    default { 'dev' }
}
if ($SkipInstall) { $makeArguments += 'SKIP_INSTALL=1' }
if ($SkipFrontendBuild) { $makeArguments += 'SKIP_FRONTEND_BUILD=1' }

$previousTimeout = $env:DEER_FLOW_GATEWAY_STARTUP_TIMEOUT
$previousPath = $env:PATH
Push-Location -LiteralPath (Join-Path $PSScriptRoot '..')
try {
    if ($PSCmdlet.ParameterSetName -in 'Start', 'Production') {
        $python = Join-Path (Get-Location).Path 'backend/.venv/Scripts/python.exe'
        if (!(Test-Path -LiteralPath $python -PathType Leaf)) {
            $python = Get-Command python.exe -CommandType Application -ErrorAction SilentlyContinue |
                Where-Object Source -NotLike '*\Microsoft\WindowsApps\*' |
                Select-Object -First 1 -ExpandProperty Source
        }
        if (!$python) { throw 'Python was not found. Run uv sync in backend or add Python to PATH.' }

        # Make launches the dependency check through cmd.exe. Use the full executable path.
        $makeArguments += 'PYTHON="' + $python + '"'
        $env:PATH = (Split-Path -Parent $python) + [IO.Path]::PathSeparator + $previousPath
        if ($null -eq $previousTimeout) { $env:DEER_FLOW_GATEWAY_STARTUP_TIMEOUT = '120' }
    }
    & $make.Source @makeArguments
    $exitCode = $LASTEXITCODE
} finally {
    $env:PATH = $previousPath
    $env:DEER_FLOW_GATEWAY_STARTUP_TIMEOUT = $previousTimeout
    Pop-Location
}
exit $exitCode
