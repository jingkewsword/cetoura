# 听写后端与浮窗的独立验证方案

默认应用在 CPU 上运行。[试用版](cuda-trial.md)可选 PyTorch CUDA 定稿。没有 GPU 组件时，启动、听写和打包都不需要 PyTorch、CUDA 或 Rust。

## 先替换定稿

现有 [Controller.start_recording](../app/main.py) 把两个回调传给 [LiveTranscript](../app/segments.py)。预览和定稿已经分开，可以沿用这条边界。

| 责任 | 输入与输出 | 谁拥有状态 |
| --- | --- | --- |
| 采集和分段 | 16 kHz 单声道，512 个样本一帧。低能量处分段，尾段完整送出 | 应用保留原始录音，决定切点和顺序 |
| 预览 | 每次开始新建流，按帧接收，返回可修订文字或无更新 | X-ASR。取消或结束后丢弃流，预览不参与上屏 |
| 定稿 | 每次处理一个完整片段，返回原始文字或明确错误 | 一个常驻工作进程串行管理模型、预热、缓存和图 |
| 文本交付 | 只拼接当前会话的定稿，按现有配置处理词典、数字和目标窗口 | 应用独占粘贴权。浮窗只看显示状态 |

试用版通过 `decode_segment` 选择定稿引擎。CPU 千问和快速模型保留在内存中，GPU 预热不阻塞录音。后续再评估延迟装入 CPU 千问对内存和回退延迟的影响。

## 当前试用协议

[父进程](../app/gpu.py)启动程序目录内的[工作进程](../experiments/cuda_worker.py)。工作进程用静音样本预热，返回带引擎标识和协议版本 1 的 JSON 行。请求为两个小端 uint32（递增序号、采样数），随后是单声道 float32 小端音频，最多 13 秒。响应为含序号和文本的 UTF-8 JSON 行，上限 64 KiB。父进程串行请求，预热超时 90 秒，每段超时 8 秒。进程异常或响应无效时关闭工作进程，重试同一段音频。应用只记录故障类别，丢弃工作进程的标准错误输出。

## 后续多后端接口草案（未实现）

父进程启动明确选择的本地工作程序。用继承的双向标准管道传消息，日志另走 stderr，无需监听网络端口。CPU 版可直接调用相同语义的进程内接口。后端的 Python 对象、GPU 指针和文件路径都不进入 UI。

| 操作 | 最少字段 | 规则 |
| --- | --- | --- |
| 探测 | protocol、backend、device、model、precision、capabilities | 分开报告分段定稿、流式预览、静态缓存、图回放。能力以预热自检为准 |
| 加载与预热 | 配置版本、模型标识、设备标识 | 返回 ready 或错误码。换模型先结束旧任务并释放旧模型，避免双份常驻 |
| 定稿 | session、segment、attempt、samples、音频 | 接收单声道小端 float32。用采样数校验长度。一次只执行一段，每段重置缓存 |
| 返回 | 同一组标识、状态、原文、推理耗时 | 父进程只接收仍有效的首次成功结果。文字不写诊断日志 |
| 取消和卸载 | session 或进程代次 | 立即作废旧结果，丢弃排队请求。正在执行的步骤安全退出后才能复用缓存。进程退出释放显存 |

可用 4 字节小端无符号数表示 UTF-8 JSON 头长度，随后读头和由 samples 指定的原始音频。限制头长和采样数，校验协议版本、数据类型和完整帧。损坏帧关闭连接。音频不转 Base64。读取回复和写管道均在后台进行，采集回调不等推理。首版只让定稿跨进程。

模型缺失、显存不足、超时、进程退出、输出未正常结束时，让当前请求失效，把保留的同一段交还 CPU。晚到结果不能覆盖重试结果。整段重跑时废弃此前所有未交付片段，禁止重复粘贴。预览失败继续定稿。取消后立刻开始下一次录音时，即使旧进程返回也不得改变浮窗、粘贴或词库。

## 发行与 GPU 候选

基础包、后端、模型分开管理。每个可选包标明系统、架构、运行库、驱动范围、模型格式、哈希、版本和许可证。后端自带依赖搜索路径，不改系统 PATH。安装或更新失败保留上一个可用版本。默认不联网获取模型。编译工具、缓存、词库、调试录音和测试数据均不随包。

| 路线 | 下一项有区分力的验证 |
| --- | --- |
| PyTorch CUDA FP16 | 保留已验证的单步图作为速度和准确度基线。先测独立进程崩溃、快速取消、低显存和冷启动回退。运行包裁剪后在没有开发环境的 Windows 上重测 |
| 原生 C/C++ | [qwen-asr](https://github.com/antirez/qwen-asr) 可参考原权重、CUDA 和 cuBLAS 的实现，作者列出的 CUDA 测试平台为 Linux GB10。先检查 Windows 和 Turing 的 FP16 支持。另用 [asr.cpp](https://github.com/hqu-little-boy/asr.cpp) 评估 GGML CUDA 或 Vulkan。格式转换和量化分开比较，计入音频编码器体积 |
| ONNX Runtime CUDA | 先单独导出 FP16 单步解码。核对节点分配、静态形状、固定地址和 KV 驻留。按 [ORT 的 CUDA Graph 条件](https://onnxruntime.ai/docs/execution-providers/CUDA-ExecutionProvider.html#using-cuda-graphs-preview) 做 I/O 绑定，避免逐步传回完整词表或 KV。已有 INT8 图出现 CPU 节点，不直接沿用 |
| Radeon RX 9070 XT | 优化目标，未实测。先按 [AMD Windows 矩阵](https://rocm.docs.amd.com/projects/radeon-ryzen/en/latest/docs/compatibility/compatibilityrad/windows/windows_compatibility.html) 新建单独的 PyTorch ROCm 环境。依次测普通 FP16、静态缓存、可用的图回放。每步独立开关。以 [Windows ML 的 AMD GPU 执行提供程序](https://learn.microsoft.com/en-us/windows/ai/new-windows-ml/supported-execution-providers) 或 Vulkan 作为独立候选 |

AMD 的 Windows 发行只包含部分 ROCm 组件。PyTorch 的 HIP 版也可暴露 `torch.cuda` 接口，检测时区分 `torch.version.hip` 和 `torch.version.cuda`，再验证算子和实际设备。不可据此推断图回放、精度或速度相同。缺少图能力时保留普通解码，无法满足延迟或稳定性时再回 CPU。暂不安装 AMD 依赖或写设备分支。

## Rust 与 GPUI 怎么低成本验证

1. **先验证界面。** 用预先生成的虚构事件驱动现有浮窗与独立 GPUI 小程序。事件只含会话号、序号、状态、音量、预览文本、目标屏幕和缩放。覆盖首字、改字、变长、取消、重新开始。这里不需要显卡推理、麦克风权限或真实词库。
2. **只接显示。** 沿用现有热键、采集、识别和粘贴。音量和预览只取最新值，开始、结束、取消按序处理。动画用帧时钟插值，显示速度不依赖模型出字频率。[GPUI 的 focus 选项](https://docs.rs/gpui/latest/gpui/struct.WindowOptions.html) 只控制创建时焦点，显示、移动、缩放和隐藏还要单独验证 Win32 不激活、透明边界和任务栏行为。
3. **最后决定是否迁移宿主。** 如果原型在混合 DPI 双屏、负坐标副屏、网页输入框、连续按键和 GPU 忙时仍保持焦点，比较首帧、帧间隔 P95、空闲内存和打包体积。Rust 核心可独立测试会话、切段和后端选择，GPUI 和平台操作放在外层。不要让绘制线程持有模型锁。
4. **后端可脱离界面验证。** 先用假工作进程返回乱序结果、延迟、重复回复、错误和断管。回放相同 WAV 时固定采样、切点、热词和贪心解码，分别报告模型冷加载、热推理、末帧到定稿、真实粘贴，以及磁盘、常驻内存和专用显存。只有硬件实测通过的组合才列入支持清单。

[Qwen3-ASR 官方流式示例](https://github.com/QwenLM/Qwen3-ASR#streaming-inference) 使用 vLLM。当前实验的图回放只加速给定音频后的逐 token 解码。要替换 X-ASR，需验证持续增量输入时的首字、更新间隔、回改次数、错字和定稿排队。优先保证定稿能立即运行。
