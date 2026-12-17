# 本地听写模型

打开「设置 → 识别」。已有模型时选中包含基础模型和词表的目录，点「应用」。首次使用时可点「下载或补齐模型」，仅下载基础模型和配套文件。使用在线听写可以不下载本地模型，此时没有本地回退。

普通无模型包默认下载到 `%APPDATA%\jksword\cetoura\models`。手动选择的目录随个人配置保存，换版本可继续使用。便携模式在程序旁放置空的 `portable.flag`，重启后使用独立配置。听写方案另选的本地目录优先。无需查找其他磁盘。

| 需要的能力 | 来源 | 在所选目录中的位置 |
| --- | --- | --- |
| 基础识别 | [SenseVoiceSmall](https://huggingface.co/csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17) 和 [Silero VAD](https://huggingface.co/csukuangfj/vad) | 根目录放 model.int8.onnx、tokens.txt 和 silero_vad.onnx |
| 流式预览 | [X-ASR 流式 480 ms INT8](https://k2-fsa.github.io/sherpa/onnx/x-asr/index.html) | x-asr 下放 encoder.int8.onnx、decoder.onnx、joiner.int8.onnx 和 tokens.txt |
| CPU 定稿 | [Qwen3-ASR 0.6B INT8](https://k2-fsa.github.io/sherpa/onnx/qwen3-asr/pretrained.html) | qwen3-asr 下放 conv_frontend.onnx、encoder.int8.onnx、decoder.int8.onnx，保留 tokenizer 子目录 |
| CUDA / RX 9070 XT 定稿 | [千问 0.6B](https://huggingface.co/Qwen/Qwen3-ASR-0.6B) 或 [千问 1.7B](https://huggingface.co/Qwen/Qwen3-ASR-1.7B) | 分别在 qwen-fp16 或 qwen-17-fp16 下保留原始 safetensors 权重、索引、配置和分词文件 |

下载时请查看各模型的许可。GPU 定稿还需要兼容的驱动和对应的 CUDA 或 ROCm 运行库。两种显卡共用原始 BF16 权重，加载时转为 FP16。首次切换目录后请先应用，再选择预览和定稿引擎。
