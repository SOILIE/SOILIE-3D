param(
    [string]$Selector = (Join-Path $PSScriptRoot '../.codex/active-review-controls.json'),
    [string]$Credentials = $env:SOILIE_R2_CREDENTIAL_FILE,
    [switch]$NoOpen,
    [switch]$Check
)
$ErrorActionPreference = 'Stop'
$python = if ($env:SOILIE_PYTHON) { $env:SOILIE_PYTHON } else { 'python' }
$cliArgs = @('-B', (Join-Path $PSScriptRoot 'review_controls.py'), 'browse', '--selector', $Selector)
if ($Credentials) { $cliArgs += @('--credentials', $Credentials) }
if ($NoOpen) { $cliArgs += '--no-open' }
if ($Check) { $cliArgs += '--check' }
& $python @cliArgs
exit $LASTEXITCODE
