# No param block: preserve Python options such as -m and --help verbatim.
$ErrorActionPreference = 'Stop'
if ($args.Count -eq 0) {
    Write-Output 'Usage: ./scripts/run-method.ps1 -m serverless.<module> [arguments...]'
    exit 2
}
$methodArgs = @('-B') + $args
$python = if ($env:SOILIE_PYTHON) { $env:SOILIE_PYTHON } else { 'python' }
$startInfo = [Diagnostics.ProcessStartInfo]::new()
$startInfo.FileName = $python
$startInfo.WorkingDirectory = (Resolve-Path (Join-Path $PSScriptRoot '..')).Path
$startInfo.UseShellExecute = $false
if ($startInfo.PSObject.Properties['ArgumentList']) {
    foreach ($argument in $methodArgs) { $startInfo.ArgumentList.Add([string]$argument) }
} else {
    # Windows PowerShell 5.1 lacks ArgumentList. Quote for Python's Windows CRT
    # parser explicitly; native PowerShell invocation loses empty arguments and
    # embedded quotes in that host. No shell or command-string evaluation occurs.
    function Quote-NativeArgument([AllowEmptyString()][string]$Value) {
        $quoted = '"'
        $slashes = 0
        foreach ($character in $Value.ToCharArray()) {
            if ($character -eq '\') { $slashes++; continue }
            if ($character -eq '"') {
                $quoted += ('\' * (2 * $slashes + 1)) + '"'
            } else { $quoted += ('\' * $slashes) + $character }
            $slashes = 0
        }
        return $quoted + ('\' * (2 * $slashes)) + '"'
    }
    $startInfo.Arguments = ($methodArgs | ForEach-Object { Quote-NativeArgument ([string]$_) }) -join ' '
}
$process = [Diagnostics.Process]::Start($startInfo)
try {
    $process.WaitForExit()
    $code = $process.ExitCode
} finally { $process.Dispose() }
exit $code
