# Shared Windows entry point for the foreground development commands.
param(
    [Parameter(Mandatory)][ValidateSet('all', 'backend', 'frontend')][string]$Service,
    [int]$BackendPort,
    [int]$FrontendPort,
    [int]$StartupTimeout = 120
)

$ErrorActionPreference = 'Stop'
$root = (Get-Item -LiteralPath (Join-Path $PSScriptRoot '..')).FullName
$python = Join-Path $root 'backend/.venv/Scripts/python.exe'
if (!(Test-Path -LiteralPath $python -PathType Leaf)) {
    $python = Get-Command python.exe -CommandType Application -ErrorAction SilentlyContinue |
        Where-Object Source -NotLike '*\Microsoft\WindowsApps\*' |
        Select-Object -First 1 -ExpandProperty Source
}
if (!$python) { throw 'Python was not found. Install Python or run uv sync in backend.' }

& $python (Join-Path $PSScriptRoot 'dev.py') $Service --backend-port $BackendPort --frontend-port $FrontendPort --startup-timeout $StartupTimeout
exit $LASTEXITCODE
