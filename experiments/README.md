# 本地 FP16 听写实验

本目录只提供离线回放和对照测试，不改变鲸尾的安装依赖、托盘程序、快捷键或用户配置。模型仅从指定目录加载。命令只打印统计信息，不写录音或转写内容。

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
uv venv --python 3.12 .tmp-run/torch-env
$py = ".tmp-run/torch-env/Scripts/python.exe"
uv pip install --python $py "torch==2.8.0+cu128" --index-url https://download.pytorch.org/whl/cu128
uv pip install --python $py "transformers==4.57.6" "numpy==2.2.6" "safetensors==0.8.0" "sherpa-onnx==2.0.1" "pypinyin==0.55.0"
uv pip install --python $py --no-deps "qwen-asr==0.0.6"
```

最后一行仅安装官方模型实现。实验直接加载包内的 transformers_backend，跳过网页演示、强制对齐和服务端依赖。模块目录与接口依赖固定版本，升级前需重测。

下载官方仓库版本 `5eb144179a02acc5e5ba31e748d22b0cf3e303b0` 的 model.safetensors、全部 JSON 配置和 merges.txt 到 models/qwen-fp16。权重的 SHA-256 为 `79d6cbd4c98c7bbffe9db2edac07f56cd6637d0d5944b27f6c2b8353840323ea`。模型和本地音频均不提交。另按 [README](../README.md#流式预览与分段定稿) 准备 CPU 基线及可选的流式预览模型。

## 复测

用自有的短 WAV 替换下方文件名。可用 `--join 3 2 1` 把第 3、2、1 条依次拼成长句，合计不超过 13 秒。计时前整批预热一次。GPU 各模式交替顺序，按输入样本比较 token 和文字，不一致时返回非零退出码。每组的第 0 轮只用于预热。CPU 与 GPU 之间需另外核对准确度。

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
- 本实验不加载应用个人词典，也没有把 FP16 接到主程序。接入前还需处理模型不可用、显存不足、取消后丢弃结果以及回退到 CPU 等情况。
- 常驻 GPU 适合需要频繁听写的场景。打包时应将 GPU 后端独立分发，不能把测试环境和第三方模型直接打进默认安装包。
