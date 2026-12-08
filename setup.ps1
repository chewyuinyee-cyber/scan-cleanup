$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
function Check-Exit([string]$Step) { if ($LASTEXITCODE -ne 0) { throw "$Step failed (exit $LASTEXITCODE)" } }
# Install everything inside this new project, never into an existing application.
if (-not (Test-Path '.tools\bin\uv.exe')) {
    python -m pip install --target .tools uv
    Check-Exit 'Install uv'
}
if (-not (Test-Path '.venv\Scripts\python.exe')) {
    .\.tools\bin\uv.exe python install 3.12 --install-dir .runtime --no-bin
    Check-Exit 'Install Python 3.12'
    $RuntimePython = Get-ChildItem '.runtime' -Directory | Where-Object Name -Like 'cpython-3.12.*-windows-x86_64-none' | Sort-Object Name -Descending | Select-Object -First 1
    if (-not $RuntimePython) { throw 'Python 3.12 runtime not found' }
    .\.tools\bin\uv.exe venv --python (Join-Path $RuntimePython.FullName 'python.exe') .venv
    Check-Exit 'Create environment'
}
$Requirements = if (Test-Path 'requirements.lock.txt') { 'requirements.lock.txt' } else { 'requirements.txt' }
.\.tools\bin\uv.exe pip install --python .venv\Scripts\python.exe -r $Requirements
Check-Exit 'Install dependencies'
$NodeDirectory = Join-Path $PSScriptRoot '.runtime\node-v22.16.0-win-x64'
if (-not (Test-Path (Join-Path $NodeDirectory 'node.exe'))) {
    New-Item -ItemType Directory -Path '.runtime' -Force | Out-Null
    Invoke-WebRequest -Uri 'https://nodejs.org/dist/v22.16.0/node-v22.16.0-win-x64.zip' -OutFile '.runtime\node.zip'
    Expand-Archive -LiteralPath '.runtime\node.zip' -DestinationPath '.runtime' -Force
}
$env:PATH = "$NodeDirectory;$env:PATH"
Push-Location frontend
try {
    if (Test-Path 'package-lock.json') { & (Join-Path $NodeDirectory 'npm.cmd') ci } else { & (Join-Path $NodeDirectory 'npm.cmd') install }
    Check-Exit 'Install dashboard dependencies'
    & (Join-Path $NodeDirectory 'npm.cmd') run build
    Check-Exit 'Build dashboard'
} finally { Pop-Location }
.\.venv\Scripts\python.exe -m pytest -q
Check-Exit 'Prototype tests'
Write-Host 'Setup complete. Run scanprep_ui.bat and open http://127.0.0.1:8600'
