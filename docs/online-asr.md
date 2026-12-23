# Cetoura 在线听写

## 0.0.3 选择在线方案

默认本地听写。新建方案后在下拉菜单选择引擎，应用后才切换。

| 引擎 | 音频何时发送 | 预览与定稿 |
| --- | --- | --- |
| 千问 3.1 Flash 非流式 | 结束录音时 | 可用本地预览，服务端一次返回全文 |
| 千问 3.1 Flash 流式 | 录音中 | 千问逐句更新预览并返回定稿，可选保留方言 |
| FunASR 实时 | 录音中 | FunASR 逐句更新预览并返回定稿 |
| OpenAI 兼容转写 | 结束录音时 | 可用本地预览，服务端返回全文 |

百炼[北京共享域名](https://help.aliyun.com/zh/model-studio/beijing-access-information)为 `dashscope.aliyuncs.com`。新业务或新功能如遇域名限制，展开业务空间设置，填写控制台的业务空间 ID，使用专属域名。新加坡在此版本使用专属域名。密钥按方案和地址保存，同一方案内只切换百炼语音模型可以沿用。切换地域或业务空间时请重新填写。

### 实时听写

[千问流式](https://help.aliyun.com/zh/model-studio/qwen-audio-asr-streaming-client-events)和 [FunASR 实时](https://help.aliyun.com/zh/model-studio/fun-asr-server-events)分别使用 `qwen-audio-3.1-asr-flash-streaming` 和 `fun-asr-realtime`，通过 `wss://<域名>/api-ws/v1/inference` 发送 16 kHz 单声道 PCM16。同一句的预览会被修订，停止录音后等待句子定稿和任务结束。不会追加一次整段在线转写。连接失败时可以按方案设置在本地重试。

**开始录音即联网。** 关闭预览只影响显示。取消会丢弃结果，无法撤回已上传的音频。流式可能更贵，请按[百炼价目表](https://help.aliyun.com/zh/model-studio/model-pricing)核对地域、模型和计费单位。连接测试在窗口内确认后才发送样本。等待时可以切换页面、取消或关窗，最多等待 10 秒。已经发出的请求仍可能计费。

确认全部句末并收到匹配的 [task-finished](https://help.aliyun.com/zh/model-studio/qwen-audio-asr-streaming-server-events) 后，解码线程即可取走有效定稿。原网络线程继续关闭连接。只有预览、有未完成的句子或任务超时都不会发送草稿。

### 千问 Flash Message

选择 [Message](https://help.aliyun.com/zh/model-studio/qwen-asr-message-client-events) 使用同一双工连接，模型为 `qwen-audio-3.1-asr-flash-message`。默认关闭两个独立选项。

- 返回中间结果可在定稿前预览，识别修订可能替换整段。全局预览控制显示。中文、英文、日语、韩语、葡萄牙语、西班牙语和印尼语支持中间结果，混入其他语种可能只返回定稿。保留方言仅作用于定稿。
- 百炼去语气词并润色同时生效，可能改变原意。此时鲸尾的原文是服务返回的润色定稿，不另有未润色版本。若另选本地整理或模型整理，仍会再处理，后者可能另行收费。失败回退到本地识别时没有百炼润色。

Message 和 Streaming 都可在方案内指定语种提示、近场拾音和断句停顿，默认自动识别、远场、800 毫秒。耳麦可试近场，改口多可试 1200 或 1800 毫秒。未发送对话上下文。

### 千问流式在线热词

在「听写方案」选择千问 3.1 Flash 流式或 Message，开启「启用本方案在线热词」，输入少量专名（例如 `云棉，Demo Service`），点击「应用」或「确定」。每套方案默认关闭，关闭后保留本机配置中的明文词条。换引擎需重新启用。静音连接测试不带词条。

开启后，每次听写只把本方案填写的在线词条随音频发给阿里云百炼。不会从个人词库或本地千问热词导入。原文模式也有效，只提高模型选择这些写法的倾向，不保证命中。原文仍跳过本地替换。

按[客户端事件](https://help.aliyun.com/zh/model-studio/qwen-audio-asr-streaming-client-events)在 run-task 的 `payload.parameters.vocabulary` 传入词到整数的映射。鲸尾固定用普通权重 4（普通范围 1–5），不用超级热词（权重 50，至多 50 个）或预编译词表。按[模型、地域和词条限制](https://help.aliyun.com/zh/model-studio/improve-asr-accuracy)，本型号每次最多 2000 个不同词。含非 ASCII 字符时总长不超过 15 字符，含空格。纯 ASCII 按空格分隔最多 7 段。用中英文逗号或顿号分隔词条。新加坡子业务空间暂不支持热词。

### 复盘听写耗时

「设置 → 调试与语料 → 保存听写分段耗时」默认关闭。应用后跨重启保留，适用于本地和在线听写。关闭后保留历史，放弃尚未写入的样本。「查看耗时统计」按当前日志及备份汇总次数、回退数和成功提交系统输入的总耗时中位数及 P95。仅复制、取消或失败的样本不参与发送耗时统计。

「打开目录」定位到运行日志旁的 `timing.jsonl`。每份 1 MiB，轮转到 `.1`、`.2`、`.3`，编号越大越早。退出后删除这四个文件即可清空。换程序目录通常会换到新的日志目录，旧文件仍在原处。每行一个 JSON 对象，按 `at`（本地开始时间，含时区）和 `id`（每次独立随机生成）定位。另有 `kind`、`edit`、`outcome`、`fallback` 和单调时钟测得的毫秒数 `ms`。未走到的步骤不填。

| ms 字段 | 读法 |
| --- | --- |
| session / total | 从开始请求或停止请求到本次结束。热键使用轮询发现松键或再次按下的时间，其他方式从处理停止命令算起 |
| stop_queue / recorder / decode_queue | 停止请求排队、录音设备收尾和合并、至后台开始定稿 |
| recognition / fallback | 首次识别或等待定稿、失败后本地重试 |
| tail / cloud | 后台定稿到发完 finish-task，随后到收到 task-finished。两段包含在流式识别等待内 |
| last_sentence / task_end | 收尾请求后若还有句末，分别量到最后句末、再到任务结束，合计约等于 cloud |
| close | 网络线程独立关闭连接，可与后处理和写入重叠，不能加到总耗时。后台写日志最多等它 1 秒，超时省略 |
| postprocess / archive / main_queue | 文字整理、归档及入队前准备、定稿等待主线程处理 |
| confirmation / write | 手动确认等待、最后一次写入尝试（含焦点校验，可能转为复制） |

`sent` 表示 SendInput 已返回并接收全部事件，不能确认屏幕呈现。手动等待也计入 total。复盘时可先按 kind、edit、fallback 和 outcome 分组，按 total 降序查看同一行的分段，避免重复相加。写入在后台进行，磁盘错误、队列满或强制退出可能漏记。

耗时日志不写音频、文本、热词、密钥、设备或用户标识，不上传，不进诊断报告。它记录的时间可与其他资料关联。录音归档和 app.log 中的原文各自单独控制，在线听写的音频和可选热词发送规则不受计时影响。

### 千问 3.1 Flash 非流式

非流式在录音中取消不会上传。请求发出后再取消，Cetoura 会丢弃迟到的结果，已经上传的音频无法撤回。

1. 在设置中添加听写方案，选择千问非流式。填写方案名、地域、业务空间 ID（北京可选）和对应的 API Key。应用设置时，程序将密钥保存在本机的 `.env` 中，`config.json` 只保存密钥引用。请勿分享 `.env`。
2. 如需测试连接，确认目标地址后再发送。测试只上传程序生成的 1 秒静音，可能计费。返回空字符串也可以通过静音测试。它只能验证服务响应，听写效果要用实际语音判断。
3. 根据需要开启「保留方言」。默认沿用百炼的普通话转写。想尽量保留原话时，请同时关闭上屏前处理。千问模型本身可能整理语气词、重复和改口，当前 [HTTP 接口](https://help.aliyun.com/zh/model-studio/qwen-audio-asr-http-api)没有列出关闭原生润色的参数，无法保证逐字还原。
4. 应用后，先说一句可以上传的短句，结束录音并检查定稿。每段最多 **5 分钟**。若本机最长录音设为 300 秒或更久，千问方案会在约 299 秒自动结束，为设备送回最后一帧留出时间。超长录音不会截断或分批上传。启用失败回退且本地模型可用时，程序会尝试在本机识别整段录音。

### 上传和返回内容

程序按[非实时语音识别的地域和音频规格](https://help.aliyun.com/zh/model-studio/non-realtime-speech-recognition-user-guide)发送单个 16 kHz、16 位、单声道 WAV，用 Base64 Data URI 放在 `input_audio.data` 中。5 分钟的 WAV 约 9.6 MB，低于该型号的 2 GB 文件上限。不会附加个人词库、历史听写或其他对话。若另行开启 API 整理，文字会交给配置的整理服务。

[适配代码](../app/online_asr.py)固定使用 `qwen-audio-3.1-asr-flash`，通过 HTTPS POST 访问以下地址。北京的地域代码是 `cn-beijing`，新加坡是 `ap-southeast-1`。

```text
https://{WorkspaceId}.{Region}.maas.aliyuncs.com/api/v1/services/aigc/multimodal-generation/generation
https://dashscope.aliyuncs.com/api/v1/services/aigc/multimodal-generation/generation
```

请求设置 `X-DashScope-SSE: disable`、`format: "wav"` 和 `sample_rate: "16000"`。只有开启保留方言才发送 `keep_dialect: true`。返回时读取完整的 `output.text`，忽略单句和时间戳。普通听写收到空白或纯标点时按未识别处理。响应缺少完整文本字段、出现服务错误或不是合法 JSON 时，连接测试也会失败。

### 排查失败

- HTTP 401 先核对 API Key、地域和工作空间。403 检查模型权限和账户状态。404 检查空间和模型是否在该地域可用。429 检查额度或稍后再试。更多说明见[百炼错误码](https://help.aliyun.com/zh/model-studio/error-code/)。
- 网络操作超时设置为 25 秒。超时后先检查网络和代理，服务端可能已经收到了音频。程序不会自动重发或跟随重定向，也不会在错误提示里显示服务端返回的原始内容。
- [离线回归测试](../tests/test_qwen_http.py)使用合成样本和模拟 HTTPS 响应，覆盖地域、请求、时长边界、静音和失败处理。真实账户的权限、费用、延迟及识别效果需通过实际调用确认。

---

以下为早期方案评估，保留供比较。评估于 2026-12-14 基于 ef86390 和 feat/streaming-dictation 的 43fcd1e 完成，未调用付费 API。0.0.2 的行为见[试用说明](trial-0.0.2.md)。下文的流式方案和价格估算仅供参考。

## 先做哪两种体验

保留默认离线。先让用户能选“本地预览，松键后交给千问 Flash 定稿”，再加“千问 Flash-Message 边说边出字”。前者在取消录音时可以做到音频从未上传，后者能省掉本地模型，但开始说话就会上传。这个区别应在设置里直接写明。短句为主时，决定是否值得全程联网的关键是松键到可粘贴的等待时间。

## 评估时的实现和接入点

- 评估时的设置、首次配置和词库用 Python 的 Tkinter/ttk，中文文案写在控件里。“语言”传给识别器，建议改名“识别语言”。[胶囊](../app/main.py#L134)优先用 Win32 分层窗口与 Pillow，自绘失败回退到 Tk Canvas。两者都可以沿用。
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
