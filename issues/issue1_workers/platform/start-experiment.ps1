$ErrorActionPreference = 'Stop'

$ubuntuProject = 'D:\GZIC_Study\Ubuntu\operating_system_proj'
$tools = Join-Path $ubuntuProject 'tools'
foreach ($name in @('worker_benchmark.py', 'ecs_model.py', 'ecs_profiles.json',
                    'worker_knee_check.py', 'plot_worker_choice.py')) {
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot $name) -Destination (Join-Path $tools $name) -Force
}

$python = Join-Path $ubuntuProject '.venv\Scripts\pythonw.exe'
if (-not (Test-Path -LiteralPath $python)) {
    throw "未找到实验窗口使用的 Python：$python"
}
Start-Process -FilePath $python -ArgumentList 'tools\worker_benchmark.py' -WorkingDirectory $ubuntuProject
