param(
    [string]$Selector = (Join-Path $PSScriptRoot '../.codex/active-review-controls.json'),
    [string]$Credentials = $env:SOILIE_R2_CREDENTIAL_FILE,
    [switch]$Once,
    [ValidateRange(10, 300)][int]$PollSeconds = 15,
    [switch]$Check
)
$ErrorActionPreference = 'Stop'
$python = if ($env:SOILIE_PYTHON) { $env:SOILIE_PYTHON } else { 'python' }
$cliArgs = @('-B', (Join-Path $PSScriptRoot 'review_controls.py'), 'watch', '--selector', $Selector,
             '--poll-seconds', "$PollSeconds")
if ($Credentials) { $cliArgs += @('--credentials', $Credentials) }
if ($Once) { $cliArgs += '--once' }
if ($Check) { $cliArgs += '--check' }
& $python @cliArgs
exit $LASTEXITCODE
