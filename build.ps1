<#
打包脚本：使用仓库图标，打出【目录版】程序（dist\cetoura\cetoura.exe）。

刻意不用 --onefile：单文件版启动时要把自身解包到 %TEMP%\_MEIxxxx，
在临时目录被策略/安全软件限制、或 TEMP 被会话替换的机器上会直接报
"Could not create temporary directory!"。目录版不需要解包、不写 TEMP，稳定得多。

总是新建输出目录，避免清除上次便携包里的个人数据。
默认不带模型。-NoModels 显式排除权重，-ModelRoot 仅用于完整离线测试。
-LocalCudaRuntime 只供本机试用复用已有运行环境，生成的目录不可直接分发。
#>

param([string]$ModelRoot, [string]$Name = "cetoura", [switch]$Trial,
      [switch]$NoModels, [string]$LocalCudaRuntime,
      [string]$BuildPython, [string]$CudaPython, [string]$SettingsExe, [string]$OverlayExe,
      [string]$CudaModelRoot)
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
if (-not $CudaModelRoot) { $CudaModelRoot = $ModelRoot }
if (-not (Test-Path $python)) {
    Write-Host "[!] 找不到 .venv，先执行：" -ForegroundColor Red
    Write-Host "    uv venv .venv --python 3.13"
    Write-Host "    uv pip install --python .venv\Scripts\python.exe -r requirements.txt"
    exit 1
}

if ($includeModels) {
    & $python -I -B -X utf8 app/model_storage.py $ModelRoot $CudaModelRoot
    if ($LASTEXITCODE) { throw "Model and build paths must be separate." }
}

Write-Host "[1/3] 准备便携目录..."
$appName = $Name
if (Test-Path -LiteralPath (Join-Path $PSScriptRoot "dist\$appName")) {
    $appName += "-" + (Get-Date -Format "yyyyMMdd-HHmmss-fff")
}

# 每个包都要有 GPUI 界面。默认从当前源码构建，仍支持显式指定同版组件。
if (-not $SettingsExe) {
    $manifest = Join-Path $PSScriptRoot "experiments/gpui-overlay/Cargo.toml"
    cargo build --locked --bins --manifest-path $manifest
    if ($LASTEXITCODE) { throw "GPUI build failed" }
    $target = (cargo metadata --locked --no-deps --format-version 1 --manifest-path $manifest | ConvertFrom-Json).target_directory
    $SettingsExe = Join-Path $target "debug/cetoura-settings.exe"
}
$SettingsExe = (Resolve-Path -LiteralPath $SettingsExe -ErrorAction Stop).Path
if (-not $OverlayExe) {
    $OverlayExe = Join-Path (Split-Path -Parent $SettingsExe) 'cetoura-gpui-overlay.exe'
}
$OverlayExe = (Resolve-Path -LiteralPath $OverlayExe -ErrorAction Stop).Path

Write-Host "[2/3] PyInstaller 打包（目录版）..."
if ($appName -in @('cetoura-cli', 'cetoura-cli-fallback', 'cetoura-settings', 'cetoura-gpui-overlay')) {
    throw "Name conflicts with a bundled component."
}
$priorHostName = $env:CETOURA_HOST_NAME
Push-Location -LiteralPath (Join-Path $PSScriptRoot 'experiments/gpui-overlay/native')
try {
    $env:CETOURA_HOST_NAME = "$appName.exe"
    cargo build --release --locked
    if ($LASTEXITCODE) { throw "Native build failed" }
    $nativeDir = Join-Path ((cargo metadata --locked --no-deps --format-version 1 | ConvertFrom-Json).target_directory) 'release'
    # Freeze a matching pair before running the slower GUI packager.
    $stage = New-Item -ItemType Directory -Force -Path (Join-Path $PSScriptRoot "build/native-$appName")
    foreach ($component in @('cetoura-cli.exe', 'cetoura_native.dll')) {
        Copy-Item -LiteralPath (Join-Path $nativeDir $component) -Destination $stage.FullName
    }
} finally {
    Pop-Location
    $env:CETOURA_HOST_NAME = $priorHostName
}
& $python -m PyInstaller --noconfirm --clean --workpath build --distpath dist tools/desktop.spec -- $appName

if ($LASTEXITCODE -ne 0) {
    Write-Host "[!] PyInstaller 失败（exit $LASTEXITCODE）" -ForegroundColor Red
    exit $LASTEXITCODE
}

Write-Host "[3/3] 整理产物..."
$out = Join-Path $PSScriptRoot "dist\$appName"
# 不分发 dict.txt，防止解压升级时覆盖便携词库。首次启动按所选位置创建。
if ($includeModels) {
    $models = Join-Path $out "models"
    New-Item -ItemType Directory -Path $models | Out-Null
    foreach ($file in @("model.int8.onnx", "tokens.txt", "silero_vad.onnx")) {
        Copy-Item -LiteralPath (Join-Path $ModelRoot $file) -Destination $models
    }
    $preview = Join-Path $ModelRoot "x-asr"
    if (Test-Path -LiteralPath $preview) {
        $to = Join-Path $models "x-asr"
        New-Item -ItemType Directory -Path $to | Out-Null
        foreach ($file in @("encoder.int8.onnx", "decoder.onnx", "joiner.int8.onnx", "tokens.txt")) {
            Copy-Item -LiteralPath (Join-Path $preview $file) -Destination $to
        }
    }
    $qwen = Join-Path $ModelRoot "qwen3-asr"
    if (Test-Path -LiteralPath $qwen) {
        $to = Join-Path $models "qwen3-asr"
        New-Item -ItemType Directory -Path (Join-Path $to "tokenizer") -Force | Out-Null
        foreach ($file in @("conv_frontend.onnx", "encoder.int8.onnx", "decoder.int8.onnx",
                            "tokenizer/vocab.json", "tokenizer/merges.txt", "tokenizer/tokenizer_config.json")) {
            Copy-Item -LiteralPath (Join-Path $qwen $file) -Destination (Join-Path $to $file)
        }
    }
}
if ($CudaPython) {
    $stageArgs = @("--no-models")
    if ($includeModels) { $stageArgs = @("--models", $CudaModelRoot) }
    & $CudaPython -I -B -u tools\stage_cuda.py (Join-Path $out "cuda") @stageArgs
    if ($LASTEXITCODE) { throw "CUDA component build failed" }
}
if ($LocalCudaRuntime) {
    $cuda = New-Item -ItemType Directory -Path (Join-Path $out "cuda")
    Copy-Item -LiteralPath 'experiments\native_asr.py','experiments\cuda_worker.py' -Destination $cuda.FullName
}
Copy-Item -LiteralPath $SettingsExe -Destination (Join-Path $out "cetoura-settings.exe")
Copy-Item -LiteralPath $OverlayExe -Destination (Join-Path $out "cetoura-gpui-overlay.exe")
Copy-Item -LiteralPath (Join-Path $stage.FullName 'cetoura-cli.exe') -Destination $out
Copy-Item -LiteralPath (Join-Path $stage.FullName 'cetoura_native.dll') -Destination (Join-Path $out '_internal')
& (Join-Path $out 'cetoura-cli-fallback.exe') --help | Out-Null
if ($LASTEXITCODE) { throw "Fallback CLI smoke test failed" }
& (Join-Path $out 'cetoura-cli.exe') --help | Out-Null
if ($LASTEXITCODE) { throw "CLI smoke test failed" }
if ($Trial) {
    $cfg = [ordered]@{
        hotkey = 'right alt'
        mode = 'hybrid'
        final_backend = if ($CudaPython) { 'cuda17' } else { 'cpu' }
        num_threads = 4
        qwen_final = [bool]$CudaPython -or (Test-Path -LiteralPath (Join-Path $out 'models\qwen3-asr\decoder.int8.onnx'))
        stream_preview = Test-Path -LiteralPath (Join-Path $out 'models\x-asr\decoder.onnx')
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
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'docs\development.md') -Destination $out
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'docs\meeting.md') -Destination $out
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
Get-Item (Join-Path $out "$appName.exe") | Select-Object Name, @{n = 'MB'; e = { [math]::Round($_.Length / 1MB, 1) } }
Write-Host "完成：dist\$appName\$appName.exe" -ForegroundColor Green
