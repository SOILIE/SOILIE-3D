param(
    [string]$Bucket = $env:SOILIE_RUNTIME_BUCKET,
    [string]$Region = $env:AWS_REGION,
    [string]$Profile = ''
)
$ErrorActionPreference = 'Stop'
if (-not $Bucket) { $Bucket = 'soilie3d-data' }
if (-not $Region) { $Region = 'ca-central-1' }
$repo = (Resolve-Path (Join-Path $PSScriptRoot '../..')).Path
$common = @('--region', $Region, '--only-show-errors')
if ($Profile) { $common += @('--profile', $Profile) }
Push-Location -LiteralPath $repo
try {
    aws s3 sync "s3://$Bucket/files/assets/" assets/ --exclude '*' --include '*.obj' --include asset_rotations.csv @common
    if ($LASTEXITCODE) { throw 'Runtime asset hydration failed' }
    $dataArgs = @('s3', 'sync', "s3://$Bucket/files/data/", 'data/', '--exclude', '*')
    foreach ($name in @('object_colors.csv', 'object_sizes_manual.csv', 'triplets.csv',
        'working-combos-refined.csv', 'working-combos-bedroom.csv', 'working-combos-livingroom.csv',
        'working-combos-kitchen.csv', 'working-combos-bathroom.csv')) { $dataArgs += @('--include', $name) }
    & aws @dataArgs @common
    if ($LASTEXITCODE) { throw 'Runtime catalog hydration failed' }
    $python = if ($env:SOILIE_PYTHON) { $env:SOILIE_PYTHON } else { 'python' }
    & $python -B -m serverless.compiler.runtime_assets verify --repository . --manifest serverless/runtime-assets.json
    if ($LASTEXITCODE) { throw 'Runtime manifest verification failed' }
} finally { Pop-Location }
