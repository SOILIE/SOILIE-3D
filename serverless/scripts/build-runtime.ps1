param(
    [string]$RepositoryRoot = (Resolve-Path (Join-Path $PSScriptRoot "..\..")),
    [string]$OutputPath = (Join-Path (Resolve-Path (Join-Path $PSScriptRoot "..\..")) ".codex\runtime")
)

$ErrorActionPreference = "Stop"
$RepositoryRoot = (Resolve-Path -LiteralPath $RepositoryRoot).Path
# Resolve caller-relative output before changing directories.
$OutputPath = [IO.Path]::GetFullPath($OutputPath)
Push-Location $RepositoryRoot
try {
    $python = if ($env:SOILIE_PYTHON) { $env:SOILIE_PYTHON } else { 'python' }
    & $python -B -m serverless.compiler.build_runtime --repository $RepositoryRoot --output $OutputPath
    if ($LASTEXITCODE -ne 0) { throw "Runtime compilation failed." }
} finally {
    Pop-Location
}
