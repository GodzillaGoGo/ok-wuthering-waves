param(
  [string]$TestFile,
  [ValidateSet('baseline', 'vision', 'replay', 'all')][string]$Suite = 'all',
  [string]$PythonPath,
  [int]$TimeoutSeconds = 180
)
$ErrorActionPreference = 'Stop'
if (-not $PythonPath) {
  $PythonPath = if (Test-Path (Join-Path $PSScriptRoot '.venv\Scripts\python.exe')) {
    Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
  } elseif (Test-Path (Join-Path $PSScriptRoot '.venv\bin\python')) {
    Join-Path $PSScriptRoot '.venv\bin\python'
  } else { 'python' }
}
$runnerArgs = @('tools/run_regression.py', '--timeout', $TimeoutSeconds)
if ($TestFile) { $runnerArgs += @('--test', $TestFile) }
else { $runnerArgs += @('--suite', $Suite) }
Push-Location -LiteralPath $PSScriptRoot
try {
  & $PythonPath @runnerArgs
  $resultCode = $LASTEXITCODE
} finally { Pop-Location }
exit $resultCode
