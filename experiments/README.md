# 本地 FP16 听写实验

本目录提供离线回放和对照测试。[可选 CUDA 试用组件](../docs/cuda-trial.md)复用 native_asr.py 和 cuda_worker.py，不改变基础程序的安装依赖。模型仅从指定目录加载。基准命令只打印统计信息，不写录音或转写内容。

## 实验设计

单路、批量大小 1，16 kHz 单声道，空热词，自动判断语言。使用[官方 Qwen3-ASR](https://github.com/QwenLM/Qwen3-ASR) 的 Transformers 后端和 [0.6B 权重](https://huggingface.co/Qwen/Qwen3-ASR-0.6B)。应用保留原有 CPU INT8 方案。实验中将 BF16 源权重载入为 CUDA FP16，保留模型内部数值稳定性所需的精度转换。

| 选项 | 实现 |
| --- | --- |
| original | 官方模型的 generate，贪心解码，默认动态缓存 |
| static | 预分配并复用 GPU 上的静态 KV 缓存。手动贪心循环，首轮只取最后一个位置计算词表得分 |
| graph | 复用 static 的计算，捕获单步解码的 CUDA Graph。位置和下一步输入留在显卡上，每步只取一个生成 ID 判断结束 |
| cpu | 单独用 sherpa-onnx CPU INT8 运行，作为产品基线 |

参考 [Transformers 静态缓存](https://huggingface.co/docs/transformers/v4.57.1/en/kv_cache)、[PyTorch CUDA Graph](https://docs.pytorch.org/docs/stable/generated/torch.cuda.CUDAGraph.html) 和 [faster-qwen-asr](https://github.com/andimarafioti/faster-qwen-asr) 的逐步解码方案。本实验不依赖 torch.compile、Triton 或 FlashAttention 2。

## 独立环境

以下 PowerShell 命令在仓库根目录使用单独的 Python 3.12 虚拟环境。默认 CPU 版不需要这些依赖。Windows CUDA 轮包较大，安装前应留出足够空间。

```powershell
# 将缓存设在与实验虚拟环境相同的磁盘，也可以使用该盘已有的共享缓存。
$env:UV_CACHE_DIR = Join-Path $PWD ".uv-cache"
uv cache dir
uv venv --python 3.12 .tmp-run/torch-env
$py = ".tmp-run/torch-env/Scripts/python.exe"
uv pip install --python $py "torch==2.8.0+cu128" --index-url https://download.pytorch.org/whl/cu128
uv pip install --python $py "transformers==4.57.6" "numpy==2.2.6" "safetensors==0.8.0" "sherpa-onnx==2.0.1" "pypinyin==0.55.0"
uv pip install --python $py --no-deps "qwen-asr==0.0.6"
```

最后一行仅安装官方模型实现。实验直接加载包内的 transformers_backend，跳过网页演示、强制对齐和服务端依赖。模块目录与接口依赖固定版本，升级前需重测。

下载官方仓库版本 `5eb144179a02acc5e5ba31e748d22b0cf3e303b0` 的 model.safetensors、全部 JSON 配置和 merges.txt 到 models/qwen-fp16。权重的 SHA-256 为 `79d6cbd4c98c7bbffe9db2edac07f56cd6637d0d5944b27f6c2b8353840323ea`。模型和本地音频均不提交。另按 [README](../README.md#流式预览与分段定稿) 准备 CPU 基线及可选的流式预览模型。

## 复测

各命令已接受模型子目录参数。可把下方 `models/qwen-fp16` 等换成外置根下对应的绝对目录。报告必须放在模型根之外，推理缓存和临时文件单独写入本树 `.tmp-run/model-cache`。用自有的短 WAV 替换下方文件名。可用 `--join 3 2 1` 把第 3、2、1 条依次拼成长句，合计不超过 13 秒。计时前整批预热一次。GPU 各模式交替顺序，按输入样本比较 token 和文字，不一致时返回非零退出码。每组的第 0 轮只用于预热。CPU 与 GPU 之间需另外核对准确度。

```powershell
$env:HF_HUB_OFFLINE = "1"
$clips = @("a.wav", "b.wav", "c.wav")
& $py -m experiments.bench_gpu models/qwen-fp16 @clips --join 3 2 1 --report .tmp-run/gpu.json
& $py -m experiments.bench_gpu models/qwen-fp16 @clips --modes graph --math-sdpa
& .\.venv\Scripts\python.exe -m experiments.bench_gpu models/qwen3-asr @clips --modes cpu --join 3 2 1
& $py -m experiments.replay_fp16 models/qwen-fp16 models/x-asr a.wav long.wav
```

回放命令用 a.wav 预热，再按原速给 long.wav 送入 512 采样点的音频帧。每段复用 CPU 流式预览和 GPU 定稿引擎。wait 从提交最后一帧到定稿返回，不包含麦克风停止或目标编辑器处理粘贴。报告中的 torch_reserved_mib 是进程启动至当前的 PyTorch 内存池峰值，不等同于整个进程的专用显存。

## 合成样本对照

在 RTX 2060 12 GB、Ryzen 5 5600G、Windows 上，4 线程，8 条短句各测两次。另取 3 句拼成 10.17 秒，同样测两次。分别报告短句中位数和拼接句两次均值，单位毫秒。

| 模式 | 短句 | 拼接句 |
| --- | ---: | ---: |
| CPU INT8 | 969 | 2259 |
| original | 899 | 1941 |
| static | 767 | 1693 |
| graph | 250 | 437 |

三种 FP16 的输出在这组音频上逐 token 一致。static 同时更换了缓存与解码循环，不能把差值全部归因于 KV。单独对比自动选择的 SDPA 与强制基础数学实现时，3 个输入各跑 4 遍，自动选择总耗时 3.23 秒，基础实现 4.26 秒。没有测其他显卡。结果不代表所有语种、录音长度或实机上屏耗时。

## 适用边界

- 只支持一个串行工作线程。每段重置缓存，图捕获与模型加载有一次性开销。默认 640 个缓存位置，最多生成 384 个 token，输入过长时回到原始解码。未正常到达结束符时实验报错，避免拿截断输出比较速度。
- 实验评分不加载个人词典。试用程序在定稿后处理个人词典，模型不可用时使用 CPU。
- 常驻 GPU 适合需要频繁听写的场景。打包时应将 GPU 后端独立分发，不能把测试环境和第三方模型直接打进默认安装包。

## 两种模型的配对测试

从 [1.7B 固定版本](https://huggingface.co/Qwen/Qwen3-ASR-1.7B/tree/7278e1e70fe206f11671096ffdd38061171dd6e5) 下载全部 JSON、merges.txt 和两个权重分片到 models/qwen-17-fp16。按分片顺序校验 SHA-256。

```text
a4cd1f1a04d90b757dc7f7dd26254e69a013b19e80efe590a83c6a3bde8608d6
6e0b9d9e09e2e0238e7ef3cc8a484ab387e91b90f1900bedf88bc92d7929ccfc
```

先单独运行 bench_gpu 检查每个模型内部的三种解码路径。显存充足时再同时加载两个模型，用相同的 graph 参数串行识别。每个输入轮换先后顺序，整批预热后各测四轮。配对工具验证同一模型重复输出的一致性，不要求两个模型给出相同转写。

```powershell
& $py -m experiments.bench_gpu models/qwen-17-fp16 @clips --join 3 2 1
& $py -m experiments.paired_gpu models/qwen-fp16 models/qwen-17-fp16 @clips --join 3 2 1 --report .tmp-run/paired.json
```

在同一台 RTX 2060 12 GB 上对照前述 8 条短句和 10.17 秒拼接句。每款模型分别统计 32 次短句中位数和 4 次拼接句均值。显存另起进程，每次只加载一个模型，用 Windows 进程专用显存计数器每 100 ms 采样。

| CUDA Graph | 短句 | 拼接句 | 预热后空闲 / 连续识别峰值 |
| --- | ---: | ---: | ---: |
| 0.6B | 242 ms | 427 ms | 1999 / 2003 MiB |
| 1.7B | 326 ms | 661 ms | 4395 / 4397 MiB |

1.7B 独立测试的 original、static、graph 短句分别为 909、780、315 ms，拼接句为 1893、1613、638 ms，三种路径的生成 token 在这组输入上完全一致。配对测试与独立测试各自计时，数据会随负载变化。

## 混合词和预览复测

Windows 上使用带 System.Speech 的 PowerShell 7 和 Microsoft Huihui Desktop 语音。用新目录生成一次，两款模型共用同一批语音。预览测试使用安装 sherpa-onnx 的应用环境，独立进程不加载 PyTorch、定稿模型或 UI。

```powershell
pwsh -NoProfile -File experiments/generate_mixed.ps1 -OutputDir .tmp-run/mixed
& $py -m experiments.score_mixed models/qwen-fp16 .tmp-run/mixed
& $py -m experiments.score_mixed models/qwen-17-fp16 .tmp-run/mixed
& .\.venv\Scripts\python.exe -m experiments.bench_preview models/x-asr long.wav
```

按[原先的合成测试](../docs/local-asr-check.md)对照，两个模型均为 22/22。另测 [20 条新句子](mixed.txt)，去除标点、空白和大小写差异后，均为 18/20。两款都错了 Tauri。0.6B 另错 git status，1.7B 另错 GPUI。英文子串计数只作定位，不能替代整句评分。未人工复核合成器的英文发音，不能据此断定真人识别率相同。

预览测试以加载模型前为基线，同时报告工作集与私有提交量的增量，单位 MiB，二者不能相加。CPU 为进程 CPU 时间除以经过时间和逻辑处理器数。首条结果包含录音起始静音，更新间隔只统计文本变化，不含绘制。后续接入和打包验证见[后端与浮窗方案](../docs/asr-backends.md)。
