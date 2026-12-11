param(
    [string]$Selector = (Join-Path $PSScriptRoot '../.codex/active-review-controls.json'),
    [string]$Credentials = $env:SOILIE_R2_CREDENTIAL_FILE,
    [switch]$Once,
    [ValidateRange(10, 300)][int]$PollSeconds = 15,
    [switch]$Check
)
$ErrorActionPreference = 'Stop'
$runner = Join-Path $PSScriptRoot 'run-method.ps1'
$cliArgs = @('-m', 'serverless.cloud_benchmark.review_dashboard', '--selector', $Selector,
             '--poll-seconds', "$PollSeconds")
if ($Credentials) { $cliArgs += @('--credentials', $Credentials) }
if ($Once) { $cliArgs += '--once' }
if ($Check) { $cliArgs += '--check' }
& $runner @cliArgs
exit $LASTEXITCODE
