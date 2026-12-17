<#
打包脚本：使用仓库图标，打出【目录版】程序（dist\cetoura\cetoura.exe）。

刻意不用 --onefile：单文件版启动时要把自身解包到 %TEMP%\_MEIxxxx，
在临时目录被策略/安全软件限制、或 TEMP 被会话替换的机器上会直接报
"Could not create temporary directory!"。目录版不需要解包、不写 TEMP，稳定得多。

总是新建输出目录，避免清除上次便携包里的个人数据。
默认不带模型。-NoModels 显式排除权重，-ModelRoot 仅用于完整离线测试。
-Trial -RocmTrial 只生成含 AMD 工作脚本和自检的本体。模型、ROCm 运行库单独准备。
-LinkAssets 仅供本机复用同盘只读模型及运行库，禁止原地改写链接文件。
-LocalCudaRuntime 只供本机试用复用已有运行环境，生成的目录不可直接分发。
#>

param([string]$ModelRoot, [string]$Name = "cetoura", [switch]$Trial,
      [switch]$NoModels, [switch]$RocmTrial, [switch]$LinkAssets, [string]$LocalCudaRuntime,
      [string]$BuildPython, [string]$CudaPython, [string]$SettingsExe, [string]$OverlayExe,
      [string]$CudaModelRoot = (Join-Path $PSScriptRoot "models"))
if ($Name -notmatch '^[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*$') { throw "Invalid name" }
$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot

$python = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if ($BuildPython) { $python = $BuildPython }
if (($CudaPython -or $LocalCudaRuntime) -and -not $Trial) { throw "CUDA is an optional trial component. Use -Trial." }
if ($LocalCudaRuntime) {
    if ($CudaPython -or ($ModelRoot -and -not $NoModels)) {
        throw "Local runtime requires an unbundled trial without -CudaPython."
    }
    $LocalCudaRuntime = (Resolve-Path -LiteralPath $LocalCudaRuntime).Path
    if (-not (Test-Path -LiteralPath (Join-Path $LocalCudaRuntime 'python.exe') -PathType Leaf)) {
        throw "Expected a staged CUDA runtime containing python.exe."
    }
}
$includeModels = $ModelRoot -and -not $NoModels
if ($RocmTrial -and (-not $Trial -or $CudaPython -or $LocalCudaRuntime -or $includeModels)) {
    throw "Use -Trial -RocmTrial for the core only. Supply models and runtime separately."
}
if (-not (Test-Path $python)) {
    Write-Host "[!] 找不到 .venv，先执行：" -ForegroundColor Red
    Write-Host "    uv venv .venv --python 3.13"
    Write-Host "    uv pip install --python .venv\Scripts\python.exe -r requirements.txt"
    exit 1
}

Write-Host "[1/3] 准备便携目录..."
$appName = $Name
if (Test-Path -LiteralPath (Join-Path $PSScriptRoot "dist\$appName")) {
    $appName += "-" + (Get-Date -Format "yyyyMMdd-HHmmss-fff")
}

# 每个包都要有 GPUI 界面。默认从当前源码构建，仍支持显式指定同版组件。
if (-not $SettingsExe) {
    Push-Location -LiteralPath (Join-Path $PSScriptRoot "experiments/gpui-overlay")
    try {
        cargo build --locked --bins
        if ($LASTEXITCODE) { throw "GPUI build failed" }
        $target = (cargo metadata --locked --no-deps --format-version 1 | ConvertFrom-Json).target_directory
        if ($LASTEXITCODE -or -not $target) { throw "Cannot locate GPUI binaries" }
    } finally {
        Pop-Location
    }
    $SettingsExe = Join-Path $target "debug/cetoura-settings.exe"
}
$SettingsExe = (Resolve-Path -LiteralPath $SettingsExe -ErrorAction Stop).Path
if (-not $OverlayExe) {
    $OverlayExe = Join-Path (Split-Path -Parent $SettingsExe) 'cetoura-gpui-overlay.exe'
}
$OverlayExe = (Resolve-Path -LiteralPath $OverlayExe -ErrorAction Stop).Path

Write-Host "[2/3] PyInstaller 打包（目录版）..."
$iconPath = Join-Path $PSScriptRoot "assets\icon.ico"
& $python -m PyInstaller --exclude-module tkinter `
    --noconfirm --clean --onedir --noconsole `
    --name $appName `
    --icon $iconPath `
    --collect-all sherpa_onnx `
    --collect-all sounddevice `
    --collect-all pystray `
    --collect-all pypinyin `
    --copy-metadata pystray `
    --add-data "$PSScriptRoot\LICENSE;." `
    --add-data "$PSScriptRoot\THIRD_PARTY.md;." `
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
function Copy-TrialModelFile([string]$Source, [string]$Destination) {
    if ($LinkAssets -and [IO.Path]::GetExtension($Source) -eq '.onnx') {
        try {
            New-Item -ItemType HardLink -Path $Destination -Target (Get-Item -LiteralPath $Source).FullName | Out-Null
            return
        } catch {
            if (Test-Path -LiteralPath $Destination) { throw }
            Write-Warning "无法建立硬链接，改用复制：$Source"
        }
    }
    [IO.File]::Copy($Source, $Destination, $false)
}
$stageOptions = @()
if ($LinkAssets) { $stageOptions += '--link-assets' }
# 不分发 dict.txt，防止解压升级时覆盖便携词库。首次启动按所选位置创建。
if ($includeModels) {
    $ModelRoot = (Get-Item -LiteralPath $ModelRoot).FullName
    $models = Join-Path $out "models"
    New-Item -ItemType Directory -Path $models | Out-Null
    foreach ($file in @("model.int8.onnx", "tokens.txt", "silero_vad.onnx")) {
        Copy-TrialModelFile (Join-Path $ModelRoot $file) (Join-Path $models $file)
    }
    $preview = Join-Path $ModelRoot "x-asr"
    if (Test-Path -LiteralPath $preview) {
        $to = Join-Path $models "x-asr"
        New-Item -ItemType Directory -Path $to | Out-Null
        foreach ($file in @("encoder.int8.onnx", "decoder.onnx", "joiner.int8.onnx", "tokens.txt")) {
            Copy-TrialModelFile (Join-Path $preview $file) (Join-Path $to $file)
        }
    }
    $qwen = Join-Path $ModelRoot "qwen3-asr"
    if (Test-Path -LiteralPath $qwen) {
        $to = Join-Path $models "qwen3-asr"
        New-Item -ItemType Directory -Path (Join-Path $to "tokenizer") -Force | Out-Null
        foreach ($file in @("conv_frontend.onnx", "encoder.int8.onnx", "decoder.int8.onnx",
                            "tokenizer/vocab.json", "tokenizer/merges.txt", "tokenizer/tokenizer_config.json")) {
            Copy-TrialModelFile (Join-Path $qwen $file) (Join-Path $to $file)
        }
    }
}
if ($CudaPython) {
    $stageArgs = if ($includeModels) { @("--models", $CudaModelRoot) } else { @("--no-models") }
    & $CudaPython -I -B -u tools\stage_cuda.py (Join-Path $out "cuda") @stageArgs @stageOptions
    if ($LASTEXITCODE) { throw "CUDA component build failed" }
}
if ($LocalCudaRuntime) {
    $cuda = New-Item -ItemType Directory -Path (Join-Path $out "cuda")
    Copy-Item -LiteralPath 'experiments\native_asr.py','experiments\cuda_worker.py' -Destination $cuda.FullName
}
Copy-Item -LiteralPath $SettingsExe -Destination (Join-Path $out "cetoura-settings.exe")
Copy-Item -LiteralPath $OverlayExe -Destination (Join-Path $out "cetoura-gpui-overlay.exe")
if ($Trial) {
    $cfg = [ordered]@{
        hotkey = 'right alt'
        mode = 'hybrid'
        final_backend = if ($CudaPython) { 'cuda17' } else { 'cpu' }
        num_threads = 4
        qwen_final = [bool]$RocmTrial -or [bool]$CudaPython -or (Test-Path -LiteralPath (Join-Path $out 'models\qwen3-asr\decoder.int8.onnx'))
        stream_preview = [bool]$RocmTrial -or (Test-Path -LiteralPath (Join-Path $out 'models\x-asr\decoder.onnx'))
    }
    if ($LocalCudaRuntime) {
        $cfg.final_backend = 'cuda17'
        $cfg.qwen_final = $true
        $cfg.stream_preview = $true
    }
    $cfg | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $out 'defaults.json') -Encoding utf8NoBOM
}
Copy-Item (Join-Path $PSScriptRoot "使用说明.txt") (Join-Path $out "使用说明.txt") -Force
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'docs\models.md') -Destination $out
$privateFiles = Get-ChildItem -LiteralPath $out -Recurse -Force | Where-Object {
    $_.Name -in @('dict.txt', 'dict.example.txt', 'debug-sessions', 'logs', 'manifest.jsonl') -or
    $_.Name -like '.env*' -or $_.Name -like 'diag-*.txt' -or $_.Name -like '*.wav' -or
    (-not $includeModels -and $_.Extension -in @('.onnx', '.safetensors', '.gguf', '.pt', '.pth', '.ckpt'))
}
if ($privateFiles -or (Test-Path -LiteralPath (Join-Path $out 'config.json'))) {
    throw "打包目录含个人数据或未请求的模型，请检查构建输入。"
}
if ($LocalCudaRuntime) {
    New-Item -ItemType Junction -Path (Join-Path $out 'cuda\runtime') -Target $LocalCudaRuntime | Out-Null
    Write-Warning "本机试用目录引用外部 CUDA 运行环境，请勿压缩分发。"
}

if ($RocmTrial) {
    $rocm = New-Item -ItemType Directory -Path (Join-Path $out "rocm")
    Copy-Item -LiteralPath 'experiments\native_asr.py','experiments\cuda_worker.py' -Destination $rocm.FullName
    # Generate the one public test sentence locally. Never copy a recording into the package.
    & "$PSScriptRoot\tools\rocm_probe.ps1" -Destination (Join-Path $out "rocm\probe.wav") -Phrase "今天天气很好，我们一起去公园散步。"
    Copy-Item -LiteralPath "docs\9070XT-测试说明.txt" -Destination (Join-Path $out "先读我.txt")
    $check = @"
@echo off
setlocal
chcp 65001 >nul
pushd "%~dp0" || exit /b 1
echo Checking CPU and RX 9070 XT. This may take several minutes.
start "" /wait "$appName.exe" --rocm-check
set "rc=%errorlevel%"
if exist "9070XT-result.txt" type "9070XT-result.txt"
echo Exit code %rc%
popd
pause
exit /b %rc%
"@
    $check.Replace("`r`n","`n").Replace("`n","`r`n") | Set-Content -LiteralPath (Join-Path $out "9070XT-自检.cmd") -Encoding ascii
}
Get-Item (Join-Path $out "$appName.exe") | Select-Object Name, @{n = 'MB'; e = { [math]::Round($_.Length / 1MB, 1) } }
Write-Host "完成：dist\$appName\$appName.exe" -ForegroundColor Green
