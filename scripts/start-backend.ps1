# Run the Gateway in this terminal.
[CmdletBinding()]
param(
    [ValidateRange(1, 65535)][int]$BackendPort = 8001,
    [ValidateRange(1, 65535)][int]$FrontendPort = 3001
)

& (Join-Path $PSScriptRoot 'run-local-service.ps1') backend $BackendPort $FrontendPort
exit $LASTEXITCODE
