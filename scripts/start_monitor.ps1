$ErrorActionPreference = "Stop"

$root = Split-Path -Parent $PSScriptRoot
$python = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path -LiteralPath $python)) {
    throw "未找到虚拟环境：$python（先运行 python -m venv .venv 并安装 requirements.txt）"
}

$outLog = Join-Path $root "monitor.out.log"
$errLog = Join-Path $root "monitor.err.log"
$proc = Start-Process -FilePath $python -ArgumentList "monitor.py" `
    -WorkingDirectory $root -WindowStyle Hidden `
    -RedirectStandardOutput $outLog -RedirectStandardError $errLog -PassThru

Start-Sleep -Seconds 3
if ($proc.HasExited) {
    throw "monitor.py 启动失败（退出码 $($proc.ExitCode)），查看 $errLog"
}

Write-Output "monitor.py 已启动，PID=$($proc.Id)，面板 http://127.0.0.1:8888/"
