# Cetoura 可选在线听写评估

2026-12-14 · 基于 ef86390，另核对 feat/streaming-dictation 的 43fcd1e。下文保留早期方案比较，未调用付费 API。0.0.2 已加入可选的整段服务定稿和独立的上屏前处理。当前行为见[试用说明](trial-0.0.2.md)，云端流式方案尚未接入。

## 先做哪两种体验

保留默认离线。先让用户能选“本地预览，松键后交给千问 Flash 定稿”，再加“千问 Flash-Message 边说边出字”。前者在取消录音时可以做到音频从未上传，后者能省掉本地模型，但开始说话就会上传。这个区别应在设置里直接写明。短句为主时，决定是否值得全程联网的关键是松键到可粘贴的等待时间。

## 当前实现和接入点

- [设置](../app/ui_settings.py#L132)、首次配置和词库用 Python 的 Tkinter/ttk，中文文案写在控件里。“语言”传给识别器，建议改名“识别语言”。[胶囊](../app/main.py#L134)优先用 Win32 分层窗口与 Pillow，自绘失败回退到 Tk Canvas。两者都可以沿用。
- [本地引擎](../app/asr.py)通过 sherpa-onnx 运行 SenseVoice 或 Paraformer。[主流程](../app/main.py#L279)拿到识别结果后做规范化、词库替换和可选 AI 整理。在线识别和文本整理应分开配置，默认关闭云端原生润色，避免两次改写。
- ef86390 的预览默认每 0.7 秒重算最近 12 秒音频。直接把这段逻辑搬到云端，长时间连续说话且每次请求能及时完成时，同一段音频可能重复发送约 17 次。短音频接口只在松键后发一次。实时接口每帧只送一次。
- 43fcd1e 已有 new_preview、decode_segment 和会话标识。建议以此为实现基础。长句分段时明确哪一端负责定稿，避免逐段上传后再发整段。仅云端模式要跳过首次本地模型下载和启动加载，混合模式缺模型时允许关闭预览。

## 设置怎么做

参考 MAW 的 web/launcher/forms/launcher-provider-language.js、launcher-form-base.js、maw/asr/openai.py 和 maw/asr_presets.py。按服务类型显示字段，把密钥与可导出的识别参数分开。Cetoura 可以保存多套命名连接，每套绑定自己的地址和密钥引用。

| 用户选择 | 需要填写 | 使用限制 |
| --- | --- | --- |
| 本地模型 | 引擎类型、模型目录、模型文件 | 检查模型和词表是否匹配。任意 EXE 需要独立的输入输出约定 |
| 兼容 OpenAI 的转写服务 | Base URL、模型 ID、可选密钥 | 支持本机、局域网和云端的 audio/transcriptions。不能据此推断支持实时传输 |
| 千问百炼 | 地域、工作空间、模型、密钥引用 | [Flash 用 HTTP](https://help.aliyun.com/zh/model-studio/qwen-audio-asr-http-api)，[Message 用 WebSocket](https://help.aliyun.com/zh/model-studio/qwen-audio-3-1-asr-flash-message) |

连接测试先检查配置，再由用户触发短样音测试。显示目标主机、是否上传、耗时和用量。切换主机不继承旧密钥。个人词库默认仅本地生效，单独选择允许发送的热词。断网时保留本次内存录音供本地重识别或手动重试，取消时丢弃，忽略迟到结果。不要把预览末尾当作整段定稿，也不要自动转发给另一家。

## 北京区价格与候选

按[百炼价目](https://help.aliyun.com/zh/model-studio/model-pricing)计算，不含免费额度和折扣。令 I、O 为一小时内各请求实际计费的输入、输出百万 Token 数。以下两组仅演示敏感度，未确认 ASR 每秒固定折算率。不要套用语音对话模型的换算规则。

| 千问 3.1 型号 | 每小时费用（元） | 4.5 万输入、1.2 万输出 | 9 万输入、1.2 万输出 |
| --- | --- | ---: | ---: |
| Flash、Filetrans | 0.8 I + 2.7 O | 0.0684 | 0.1044 |
| Flash-Message、Flash-Streaming | 6 I + 4.5 O | 0.324 | 0.594 |

上一代短音频 0.00022 元/秒、实时 0.00033 元/秒，分别合 0.792、1.188 元/小时。固定输出 1.2 万 Token 时，3.1 短音频输入低于 94.95 万、实时低于 18.9 万 Token/小时就分别更省。热词、上下文和重试应按返回用量核算。长文件走 Filetrans，实时会议可试 Streaming，输入法优先 Message。

- Fun-ASR-Flash-2026-06-15 北京区文件识别 0.792 元/小时。适合用作普通话准确性对照。
- [豆包流式 2.0](https://docs.volcengine.com/docs/doubao-voice/billing-instructions?lang=zh)一年有效的 30 小时包 28 元，用完约 0.93 元/小时。适合作实时对照。
- [Groq Whisper Large V3 Turbo](https://console.groq.com/docs/speech-to-text)每小时 0.04 美元，每次最低计费 10 秒。若每次只说 2 秒，每小时有效语音约 0.20 美元。官方 216 倍实时是处理吞吐量，不能推算短句松键延迟。

## 识别率与速度

下表取自[千问团队技术报告](https://qwenaudio.github.io/qwen-audio-3.1-asr/technical-report.pdf)同一评测流程 Panel B，指标是字错误率百分比，越低越好。模型系列成绩不能直接当作 Message 在线接口成绩。

| 测试集 | 千问 3.1 | Fun-ASR-Flash | 豆包 ASR | 腾讯 Hy-ASR 3.0 preview |
| --- | ---: | ---: | ---: | ---: |
| AISHELL-1 | 1.08 | 0.76 | 1.54 | 0.78 |
| AISHELL-2 | 2.05 | 1.93 | 2.66 | 2.15 |
| WeNetSpeech-net | 4.37 | 3.83 | 4.81 | 4.16 |
| FLEURS-zh | 2.25 | 5.52 | 8.18 | 2.38 |

[千问团队的延迟测试](https://qwenaudio.github.io/qwen-audio-3.1-asr/)中 Message 首字和尾字分别为 100、103 毫秒，豆包流式 2.0 为 570、307 毫秒。前者为 H100 自部署，后者走 API，不能作为两家公网服务的排名。

建议用同一批获准上传的样音回放，分 2 至 5 秒短指令、15 至 30 秒中英混说、超过一分钟有停顿和自我纠正的长句。包括 MAW、ASR、API、千问 3.1、路径和数字。关闭整理，分别测无热词和相同热词。记录首字、松键到定稿、松键到粘贴的中位数和 P95，另计字错误率、术语全对率、漏尾句和重复粘贴次数。按完整会话累计实际账单，包含失败重试。若本地预览加 Flash 的等待可接受且修订量相近，优先保留该组合。
