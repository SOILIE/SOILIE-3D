& (Join-Path $PSScriptRoot 'run-method.ps1') '-m' 'serverless.cloud_benchmark.watch_render_publication' @args
exit $LASTEXITCODE
