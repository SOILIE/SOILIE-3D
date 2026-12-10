# The guarded Python implementation owns input checks and output receipts.
& (Join-Path $PSScriptRoot 'run-method.ps1') 'scripts/rebuild_working_combos.py' @args
exit $LASTEXITCODE
