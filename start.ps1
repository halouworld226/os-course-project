param([int]$Port = 8766)

$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$python = Join-Path $PSScriptRoot '.venv\Scripts\python.exe'
if (-not (Test-Path $python)) {
    $pythonCommand = Get-Command python -ErrorAction SilentlyContinue
    if (-not $pythonCommand) { throw '请安装 Python 3.9+ 并加入 PATH。' }
    $python = $pythonCommand.Source
}
$toolchain = Join-Path $PSScriptRoot '.local-deployment\llvm-mingw-20241217-ucrt-x86_64\bin'
if (Test-Path $toolchain) { $env:PATH = "$toolchain;$env:PATH" }
$server = Join-Path $PSScriptRoot 'build\os_server.exe'
if (-not (Test-Path $server)) {
    $compiler = Join-Path $toolchain 'x86_64-w64-mingw32-g++.exe'
    if (-not (Test-Path $compiler)) { $compiler = 'g++' }
    & $python build.py --compiler $compiler
    if ($LASTEXITCODE -ne 0) { throw 'C++ 服务编译失败。' }
}
& $python web.py --server $server --data demo-data --web-port $Port
