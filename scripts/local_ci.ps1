param(
    [switch]$SkipSam,
    [switch]$SkipDocker
)

$ErrorActionPreference = 'Stop'
$repoRoot = Split-Path -Parent $PSScriptRoot
Set-Location $repoRoot

Write-Host "[1/5] Running unit tests..."
python -m unittest discover -s tests -v

Write-Host "[2/5] Running Python compile check..."
python -m compileall -q app.py services scripts tests

if (-not $SkipSam) {
    Write-Host "[3/5] Validating SAM template..."
    sam validate --template-file template.yaml --lint
}

if (-not $SkipDocker) {
    Write-Host "[4/5] Building container image..."
    docker build -t novapay-wallet:local .
    Write-Host "[5/5] Verifying container identity..."
    docker run --rm novapay-wallet:local id
}

Write-Host "Local CI checks completed successfully."
