# Run in the same Linux environment as the pinned Blender and generation inputs.
$ErrorActionPreference = 'Stop'
if (($args -contains '--help') -and -not ($args -contains '--prepare')) {
    Write-Output 'Usage: ./scripts/Render-PublicationRooms.ps1 [--threads N] | --prepare [builder options]'
    Write-Output 'Use --supplement --publish-plan or --supplement --run for the corrected 386-room selection.'
    Write-Output 'Use --prepare --help to list runtime preparation options; paths are Linux paths.'
    exit 0
}
$repo = (Resolve-Path -LiteralPath (Join-Path $PSScriptRoot '..')).Path
if ($args -contains '--prepare') {
    $distribution = 'SOILIE-Review-20261206'
    $index = [array]::IndexOf($args, '--wsl-distribution')
    if ($index -ge 0) {
        if ($index + 1 -ge $args.Count) { throw 'Missing value for --wsl-distribution' }
        $distribution = $args[$index + 1]
    }
} else {
    $map = Get-Content -Raw -LiteralPath (Join-Path $repo '.codex/publication-render-20261209/runtimes.json') | ConvertFrom-Json
    if (-not $map.wslDistribution) { throw 'Supply the study WSL distribution in the private runtime map' }
    $distribution = $map.wslDistribution
}
$priorWSL = $env:WSLENV
Push-Location -LiteralPath $repo
try {
    $env:WSLENV = (@($priorWSL, 'SOILIE_R2_CREDENTIAL_FILE/p') | Where-Object { $_ }) -join ':'
    & wsl.exe --distribution $distribution --exec bash scripts/Render-PublicationRooms.sh @args
    $code = $LASTEXITCODE
} finally {
    $env:WSLENV = $priorWSL
    Pop-Location
}
exit $code
