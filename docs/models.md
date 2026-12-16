# 本地听写模型

已有模型时，在「设置 → 听写方案」选择含基础模型和词表的目录，点「应用」。自定义本地方案优先使用该方案的目录。在线方案用默认目录做本地预览或失败回退，回退使用快速 CPU 模型。纯在线听写可不装本地模型。

## 首次下载与选用

1. 点击「下载基础模型」并确认目标。普通安装单独存到 `%APPDATA%\jksword\cetoura\model-downloads\sensevoice-2024-07-17`。程序旁有 `portable.flag` 时，重启后在程序目录下使用同名子目录。源码版以工作树为准。
2. 三个文件共约 240 MB。下载中可点「取消下载」，正在等待网络时可能需要等请求结束。只有三项长度和 SHA-256 全部通过才发布整套文件。已有完整套件只校验，冲突或损坏时保留原件并报错。此时可选择另一套完整目录，下载不会修补原目录。
3. 校验后点「填入草稿」。当前为自定义本地方案时只填写该方案的目录，其他情况下填写默认目录。确认后点「应用」或「确定」。取消不会切换模型。下次可再点下载按钮校验并选用。
4. 下载只含基础套件。要组合可选模型，请另备独立完整目录，按下表放置后手动选用。旧版 `models`、随包模型及手选目录仍可读取。便携版整体搬迁时一同带上 `model-downloads`。

## 目录布局

| 需要的能力 | 来源 | 在所选目录中的位置 |
| --- | --- | --- |
| 基础识别 | [SenseVoiceSmall](https://huggingface.co/csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17) 和 [Silero VAD](https://huggingface.co/csukuangfj/vad) | 根目录放 model.int8.onnx、tokens.txt 和 silero_vad.onnx |
| 流式预览 | [X-ASR 流式 480 ms INT8](https://k2-fsa.github.io/sherpa/onnx/x-asr/index.html) | x-asr 下放 encoder.int8.onnx、decoder.onnx、joiner.int8.onnx 和 tokens.txt |
| CPU 定稿 | [Qwen3-ASR 0.6B INT8](https://k2-fsa.github.io/sherpa/onnx/qwen3-asr/pretrained.html) | qwen3-asr 下放 conv_frontend.onnx、encoder.int8.onnx、decoder.int8.onnx，保留 tokenizer 子目录 |
| CUDA 定稿 | [千问 0.6B](https://huggingface.co/Qwen/Qwen3-ASR-0.6B) 或 [千问 1.7B](https://huggingface.co/Qwen/Qwen3-ASR-1.7B) | 分别在 qwen-fp16 或 qwen-17-fp16 下保留原始 safetensors 权重、索引、配置和分词文件 |

下载时请查看各模型的许可。CUDA 定稿还需要兼容的驱动和鲸尾 CUDA 组件。只有模型文件时可以使用 CPU。首次切换目录后请先应用，再选择预览和定稿引擎。

## 源码开发

在临时 PowerShell 会话中设置模型根，按实际位置替换示例。可直接使用已有完整目录，无需复制或创建联接。

```powershell
$env:CETOURA_MODEL_ROOT = 'D:\ASR'
python -B -m app.main --check
```

源码中的托盘、`--check`、`--wav` 和 `python -B -m tests.replay_local` 都优先读取这个根下的标准文件。它覆盖本地方案目录、默认目录和单独的 VAD 路径，仅影响本次进程及继承变量的源码进程，不写入配置。关闭该终端或清空变量后再启动即可恢复。打包程序忽略此变量。源码 GPU 仍需本树的 CUDA 组件，详见仓库的 `docs/cuda-trial.md`。

未指定覆盖时，本地方案使用该目录下的 VAD，缺失时可沿用有效的独立 VAD。旧版基础模型文件名和独立 VAD 保留在默认配置里。VAD 路径供检查和兼容使用，当前分段不加载这个权重。推理组件的临时目录和缓存独立放在配置目录下的 `model-cache`。下载和缓存写入遇到模型路径重叠或目录联接时会中止。下载只获取三个文件，无解包或模型转换步骤。

## 升级与可选的 DSH 授权

除源码临时覆盖外，方案目录优先于已选默认目录。外置盘断开时保留选择。没有配置目录时，普通安装先检查用户配置目录下的 models，再看随包 models。已应用的下载目录跨版本共享，单独下载但没有应用的套件不会自动启用。

默认不探测 DSH。在设置的「高级 · DSH 只读访问」中确认实际路径，默认根为用户目录下的 .dsh，可由 DSH_HOME 指定。模型和凭据独立授权，路径改变后需重新确认。撤销立即停止后续复用，保留原文件和目录选择。

- 模型授权后可把 speech-to-text/sensevoice/models 下的 sensevoice-onnx 填入默认目录，再应用；独立的 silero 目录用于兼容 VAD。只接受可信文件，原应用更新模型可能影响识别。
- 凭据授权只允许明确选择的 DeepSeek（https://api.deepseek.com）与 OpenCode Go（https://opencode.ai/zen/go/v1）整理服务读取 .credentials.yaml 中对应的 DEEPSEEK_API_KEY 或 OPENCODE_GO_API_KEY。本机环境变量和鲸尾 .env 优先。不向窗口返回密钥，不复制到配置。自动选择、自定义地址和听写服务均不能借用。使用在线服务会发送文字并可能计费，撤销不能收回已发出的请求。
