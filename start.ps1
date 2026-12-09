param(
    [int]$Port = 8000,
    [int]$Workers = 32,
    [ValidateSet('priority','fifo','round_robin','aging')][string]$Policy = 'aging',
    [int]$AgingMs = 1000,
    [int]$CacheBlocks = 256,
    [int]$DelayMs = 0
)

$ErrorActionPreference = 'Stop'
if ($Workers -lt 1 -or $Workers -gt 50) { throw 'Workers must be between 1 and 50.' }
if ($AgingMs -lt 1 -or $AgingMs -gt 600000) { throw 'AgingMs must be between 1 and 600000.' }
if ($CacheBlocks -lt 0 -or $CacheBlocks -gt 65536) { throw 'CacheBlocks must be between 0 and 65536.' }
if ($DelayMs -lt 0 -or $DelayMs -gt 2000) { throw 'DelayMs must be between 0 and 2000.' }
Set-Location $PSScriptRoot
$python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (-not (Test-Path $python)) { throw 'Create the project .venv first.' }
$toolchain = Join-Path $PSScriptRoot '.local-deployment\llvm-mingw-20241217-ucrt-x86_64\bin'
if (Test-Path $toolchain) { $env:PATH = "$toolchain;$env:PATH" }
$compiler = Join-Path $toolchain 'x86_64-w64-mingw32-g++.exe'
if (-not (Test-Path $compiler)) { $compiler = 'g++' }
$env:OS_WORKERS = [string]$Workers
$env:OS_SCHED_POLICY = $Policy
$env:OS_AGING_MS = [string]$AgingMs
$env:OS_CACHE_BLOCKS = [string]$CacheBlocks
$env:OS_DEMO_DELAY_MS = [string]$DelayMs
& $python extensions/tools/build.py --compiler $compiler --output build-extensions
if ($LASTEXITCODE -ne 0) { throw 'Extension server build failed.' }
$server = Join-Path $PSScriptRoot 'build-extensions\os_server.exe'
& $python web.py --extensions --server $server --data demo-data --web-port $Port