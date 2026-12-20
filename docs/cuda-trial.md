# 在 Windows 试用 CUDA 定稿

## 使用

带 CUDA 组件的试用包首次配置时默认用千问 1.7B 定稿。已有设置优先。显存紧张或希望更快上屏时，可改用 0.6B。未打包 CUDA 组件时仍使用 CPU。

1. 在托盘退出旧版，打开新目录中的程序。只运行一个实例。
2. 在「设置 → 听写方案 → 定稿引擎」选择模型，点「应用」。查看页底的当前状态。切换时会结束旧 GPU 进程，显存释放后加载新模型。
3. 启动时先加载本地 CPU 模型，同时预热 CUDA。CUDA 就绪前即可用 CPU 听写。首次启动可能需要数十秒。CPU 和 GPU 千问之间切换时会保留已经加载的 X-ASR 预览。
4. CUDA 组件缺失、预热失败或推理进程中断时自动回退到 CPU。检查驱动和空闲显存后，在托盘选择「重新加载模型」重试。切回 CPU 可以释放定稿占用的显存。

### 临时腾出显存

右键托盘图标，勾选「游戏模式（暂停 CUDA）」。鲸尾会结束本地 CUDA 定稿进程，保留 CPU 听写和本地预览，不会因此启用在线服务。若正在录音、识别或等待确认，会等本次听写结束再切换。等待时再次点击可以撤销。纯 CPU 和在线方案下无需开启，入口置灰。

取消勾选后按当前听写方案恢复。CUDA 在后台重新预热，期间仍可用 CPU。预热失败后继续使用 CPU，不循环重试。请留意托盘通知或在识别页刷新状态。游戏模式不修改保存的引擎偏好，退出程序后失效，不监测游戏和系统负载。

### 可选的轻量待机

选择本地方案后，在「设置 → 听写方案 → 本地定稿引擎」打开「游戏模式下轻量待机」并应用。开关默认关闭，设置会保留。开启后，进入游戏模式仍会结束原 CUDA 进程。鲸尾另起一个进程导入 Python 依赖，等你关闭游戏模式后再加载权重、预热 CUDA。如果切换时依赖还没导完，恢复会先等导入完成。

这可以把导入依赖的时间移到恢复之前，但进入游戏模式时会有一段 CPU 和磁盘开销。原试验记录中，待机进程的工作集约 500 MiB，私有提交量约 1.2 GiB，两项不能相加。希望尽量节省内存时，随时关闭开关并应用即可释放待机进程。改用 CPU 或在线方案、退出应用也会结束待机。

| 引擎 | 适用场景 |
| --- | --- |
| 快速模型 | 仅使用基础识别模型 |
| 千问 0.6B CPU INT8 | 不需要独立显卡。支持少量热词 |
| 千问 0.6B CUDA FP16 | 兼顾速度和显存。RTX 2060 12 GB 实测进程约 2 GiB |
| 千问 1.7B CUDA FP16 | 默认定稿，优先考虑中文和中英混输质量。相同机器约 4.3 GiB，速度较慢 |

数字来自[单独测量](../experiments/README.md)，不能当作所有机器的显存下限。CUDA 试用版不加热词，现有热词只用于 CPU 千问。个人词典在定稿之后照常处理。键盘操作、预览和整理预设不随定稿引擎切换。

## 从源码构建个人试用目录

基础程序仍用 Python 3.13。另按[实验环境说明](../experiments/README.md)准备 Python 3.12 GPU 虚拟环境、两套官方原始权重和 CPU 模型。使用支持 CUDA 12.8 运行库的 NVIDIA 驱动。为便携目录另留约 14 GB 空间，构建缓存和原始环境另计。

```powershell
pwsh -NoProfile -File build.ps1 -Trial -Name cetoura-cuda-trial -ModelRoot .\models -CudaPython .\.tmp-run\torch-env\Scripts\python.exe
```

CUDA 权重默认与 `-ModelRoot` 共用输入。用 `-CudaModelRoot` 可以指定另一个包含 qwen-fp16 和 qwen-17-fp16 的目录。如程序的 PyInstaller 装在另一个环境，可用 `-BuildPython` 显式指定该解释器。省略 `-CudaPython` 就不会生成 GPU 运行库。试用组件包含独立的 Python、精简运行依赖和两套校验过的权重，仅供本机测试。只复制新生成的完整程序目录，别把已使用过的目录作为发布包。

上面的完整打包命令仅供显式要求自带权重的离线测试。普通包使用 `-NoModels`，不提供 `-CudaPython` 时省去 GPU 运行库。指定 `-CudaPython` 并省略 `-ModelRoot` 时只打包 CUDA 运行环境及脚本。

### 预编译运行库

使用 `-CudaPython` 构建时，脚本会调用新运行库中的 Python 3.12，导入千问后端，将本次加载的库源码预编译为字节码。此步骤无需 GPU 和模型权重，通常会增加约 47 MiB 的未压缩文件。普通 CPU 包不包含这些文件。

请保留源码和相邻的 `__pycache__` 目录。移动或解压后，Python 按源码内容校验缓存。文件缺失或内容不匹配时会从源码加载。听写进程继续使用 `-I -B`，不会在启动时写回缓存。

### 本机复用

同一台 Windows 机器反复试用时，可以复用之前独立准备的运行环境。以下命令为每一版复制当前代码的推理脚本，并将 `cuda/runtime` 联接至指定的只读环境。运行环境目录应直接包含 Python、DLL 和对应的库。该目录不能随包移动或用于公开分发。更换依赖时改用新的独立运行环境。需要微调模型时，把实验输出放在单独的模型目录。

```powershell
pwsh -NoProfile -File build.ps1 -Trial -NoModels -LocalCudaRuntime $runtime -Name cetoura-trial
```

`-LocalCudaRuntime` 不会改写已有环境。要为已准备好的运行库补齐缓存，先在独立目录准备同版本的副本，使用下列命令处理副本，验证后再把新包指向它。每个运行库版本只需做一次。

```powershell
$runtime = (Resolve-Path -LiteralPath '.\cuda\runtime').Path
& "$runtime\python.exe" -I -B -X utf8 tools\precompile_cuda.py $runtime
```

### 单独构建组件

开发时也可以只构建组件。目标目录必须不存在。先在仓库根目录运行以下命令，放入 `cuda/` 后源码版也能选择 GPU 定稿。脚本不会下载模型或修改注册表。

```powershell
.\.tmp-run\torch-env\Scripts\python.exe -I -B tools/stage_cuda.py cuda --no-models
.\.venv\Scripts\python.exe -m tests.replay_cuda models cuda sample.wav
```

上例只准备运行库与脚本。需要自带权重时将 `--no-models` 换成 `--models <模型根>`。回放使用 12 秒以内的清晰单声道 PCM16 WAV。测试打开独立设置窗口，模拟话筒输入和粘贴，验证预热、两种 GPU 选择、故障回退和回收。只终止测试自己创建的子进程。测试不访问真实麦克风、剪贴板或在线整理。真实编辑器的粘贴、不同驱动和长时间运行仍需单独验证。
