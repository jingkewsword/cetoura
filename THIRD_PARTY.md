# 第三方组件

本项目自身代码以 **MIT** 许可发布（见 [LICENSE](LICENSE)）。运行与打包时会用到下列开源组件，各自的许可证与归属见下。

## 运行时依赖

| 组件 | 版本 | 许可证 | 用途 |
| --- | --- | --- | --- |
| [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) | 2.0.1 | Apache-2.0 | 本地语音识别推理 |
| [sounddevice](https://github.com/spatialaudio/python-sounddevice) | 0.5.6 | MIT | 麦克风采集（PortAudio） |
| [NumPy](https://numpy.org) | 2.x | BSD-3-Clause | 音频数据 |
| [pystray](https://github.com/moses-palmer/pystray) | 0.19.5 | **LGPLv3** | 系统托盘 |
| [Pillow](https://python-pillow.org) | 13.x | MIT-CMU (HPND) | 浮窗渲染与图标生成 |
| [websockets](https://github.com/python-websockets/websockets) | 15.0.1 | BSD-3-Clause | 千问和 FunASR 实时转写连接 |
| [pyperclip](https://github.com/asweigart/pyperclip) | 1.11.0 | BSD-3-Clause | 剪贴板读写 |
| [pypinyin](https://github.com/mozillazg/python-pinyin) | 0.55.0 | MIT | 词库同音匹配 |

## 可选的 Windows 设置组件

设置组件使用 [GPUI](https://github.com/zed-industries/zed) 的 gpui-pre 与 gpui-pre-platform 0.3.16 快照，以及 [GPUI Kit](https://github.com/longbridge/gpui-kit) 0.13.0（Apache-2.0）的输入控件和滚动条。依赖版本见 [Cargo.lock](experiments/gpui-overlay/Cargo.lock)。本机试用构建的组件与浮窗实验分别编译。

## 打包工具

| 组件 | 版本 | 许可证 | 说明 |
| --- | --- | --- | --- |
| [PyInstaller](https://pyinstaller.org) | 6.22.3 | GPLv2+ 附 bootloader 例外 | 打包成 exe |

> PyInstaller 的 GPL 带有 bootloader 例外，允许用它打包的程序按自己的许可证分发。

## 模型

| 模型 | 来源 | 说明 |
| --- | --- | --- |
| SenseVoiceSmall（INT8） | [FunAudioLLM/SenseVoice](https://github.com/FunAudioLLM/SenseVoice) | 本仓库**不包含**模型文件，首次运行由用户自行下载；许可证以模型仓库为准 |
| Silero VAD | [snakers4/silero-vad](https://github.com/snakers4/silero-vad) | 同上，不随仓库分发 |
| [Qwen3-ASR 0.6B](https://github.com/QwenLM/Qwen3-ASR) | [sherpa-onnx INT8](https://k2-fsa.github.io/sherpa/onnx/qwen3-asr/pretrained.html) | 本机试用包可选定稿，权重不进仓库 |
| [X-ASR](https://github.com/Gilgamesh-J/X-ASR) | [sherpa-onnx 480 ms INT8](https://k2-fsa.github.io/sherpa/onnx/x-asr/index.html) | 本机试用包可选流式预览，权重不进仓库 |

## 可选的 Radeon 试用组件

RX 9070 XT 测试包使用 AMD 发布的 [PyTorch ROCm 10.2.0](https://rocm.docs.amd.com/projects/ai-ecosystem/en/latest/frameworks/pytorch/install.html) Windows 轮包、ROCm SDK 运行库和 gfx1201 设备代码。Python、Transformers、Qwen3-ASR 和模型与下列 CUDA 组件共用来源。组件版本见 [构建清单](tools/stage_cuda.py)。自检句由 Windows 系统语音离线生成。此包用于定向适配测试，公开分发前应复核各组件、语音与模型的授权。

## 可选的 CUDA 试用组件

试用脚本使用独立的 Python 3.12、[PyTorch](https://pytorch.org/)、[Transformers](https://github.com/huggingface/transformers)、[Qwen3-ASR](https://github.com/QwenLM/Qwen3-ASR) 实现与 0.6B、1.7B 权重，详见[构建清单](tools/stage_cuda.py)。NVIDIA 运行库随所选 PyTorch 轮包提供。仓库不包含这些二进制文件和权重。试用目录仅供本机验证，公开分发前需逐项核对组件、模型和再分发条款。

## 需要注意的两项

**pystray 是 LGPLv3。** 以二进制形式分发（本项目的 exe 属于此列）时，需要随附其许可证，并让接收方能获取该库源码。它在本项目中是未经修改的独立 Python 包，指向上面的源码仓库即可满足这一点。

**模型许可证与代码许可证无关。** 代码是 MIT，模型是另一套授权；下游若把模型一起打包分发，需自行确认模型许可条件。

## 本仓库不含第三方源码副本

`app/`、`tests/` 下的代码为本项目编写，未内嵌、未复制第三方源码。图标 `assets/icon.ico` 由 `app/icon.py` 生成。所有第三方代码均通过 pip 依赖引入。
