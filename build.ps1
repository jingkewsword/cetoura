<#
打包脚本：生成图标，打出【目录版】程序（dist\cetoura\cetoura.exe）。

刻意不用 --onefile：单文件版启动时要把自身解包到 %TEMP%\_MEIxxxx，
在临时目录被策略/安全软件限制、或 TEMP 被会话替换的机器上会直接报
"Could not create temporary directory!"。目录版不需要解包、不写 TEMP，稳定得多。

如果旧版本正在运行导致 dist\cetoura 被占用，会自动改输出到
dist\cetoura-<时分>，避免整个构建失败。
#>

$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot

$python = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) {
    Write-Host "[!] 找不到 .venv，先执行：" -ForegroundColor Red
    Write-Host "    uv venv .venv --python 3.13"
    Write-Host "    uv pip install --python .venv\Scripts\python.exe -r requirements.txt"
    exit 1
}

Write-Host "[1/3] 生成图标..."
& $python -c "from app.icon import write_ico; from pathlib import Path; write_ico(Path('assets/icon.ico')); print('icon ok')"

$appName = "cetoura"
$target = Join-Path $PSScriptRoot "dist\$appName"
if (Test-Path $target) {
    try {
        Remove-Item $target -Recurse -Force -ErrorAction Stop
    }
    catch {
        $appName = "cetoura-" + (Get-Date -Format "HHmm")
        Write-Host "[!] dist\cetoura 正被占用（旧版本还在运行？），本次输出到 dist\$appName" -ForegroundColor Yellow
    }
}

Write-Host "[2/3] PyInstaller 打包（目录版）..."
$iconPath = Join-Path $PSScriptRoot "assets\icon.ico"
& $python -m PyInstaller `
    --noconfirm --clean --onedir --noconsole `
    --name $appName `
    --icon $iconPath `
    --collect-all sherpa_onnx `
    --collect-all sounddevice `
    --collect-all pystray `
    --add-data "LICENSE;." `
    --add-data "THIRD_PARTY.md;." `
    --hidden-import pystray._win32 `
    --hidden-import pyperclip `
    --workpath "build" --specpath "build" --distpath "dist" `
    --paths . `
    "launcher.py"

if ($LASTEXITCODE -ne 0) {
    Write-Host "[!] PyInstaller 失败（exit $LASTEXITCODE）" -ForegroundColor Red
    exit $LASTEXITCODE
}

Write-Host "[3/3] 整理产物..."
$out = Join-Path $PSScriptRoot "dist\$appName"
Remove-Item (Join-Path $out "logs") -Recurse -Force -ErrorAction SilentlyContinue
Copy-Item (Join-Path $PSScriptRoot "dict.txt") (Join-Path $out "dict.txt") -Force
Copy-Item (Join-Path $PSScriptRoot "使用说明.txt") (Join-Path $out "使用说明.txt") -Force
Get-Item (Join-Path $out "$appName.exe") | Select-Object Name, @{n = 'MB'; e = { [math]::Round($_.Length / 1MB, 1) } }
Write-Host "完成：dist\$appName\$appName.exe（整个文件夹一起拷走即可用）" -ForegroundColor Green
