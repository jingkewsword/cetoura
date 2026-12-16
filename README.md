# cetoura

**0.0.4 开发版** · [试用与升级](docs/trial-0.0.4.md) · [独立 GPUI 演示](experiments/gpui-overlay/README.md)

[设置设计讨论稿](docs/settings-design.md)逐页说明何时生效、哪些数据会联网或写入文件，以及对应的代码入口。[离线交互版](docs/settings-design.html)可单独下载后用浏览器打开，切换听写方案、文字清理和留存方式，比较数据去向。

Windows 上的本地语音输入。源码默认用右 Ctrl，短按切换录音，长按松开上屏。默认在 CPU 上识别，试用版可选 CUDA 或在线服务定稿。

支持麦克风听写、离线 WAV 转写和可选的手动文字整理。见[听写流程与验证计划](docs/cetoura-roadmap.md)和[模型对照](docs/local-asr-check.md)。

## 名字

鲸的尾鳍划开水面，留下一道痕——像笔尖划过纸。**鲸尾的笔**，说的就是这件事。

拉丁语里，鲸鱼座尾部的那颗星叫 **Cauda Ceti**，直译就是「鲸之尾」。

`cetoura` 由两个希腊词拼成：`ketos`（鲸）+ `oura`（尾）。取这个名字，是想让工具的产出像那道尾迹——轻、快、留得下来。

## 安装

```powershell
uv venv .venv --python 3.13
uv pip install --python .venv\Scripts\python.exe -r requirements.txt
cargo build --locked --manifest-path experiments/gpui-overlay/Cargo.toml --bins
if ($LASTEXITCODE) { throw 'GPUI build failed' }
Copy-Item experiments/gpui-overlay/target/debug/cetoura-*.exe .
.venv\Scripts\python.exe -m app.main
```

需要 Windows 10/11 64 位、Python 3.13、Rust MSVC 工具链、Windows SDK 和一个麦克风。

## 需要自己准备什么

程序不附带模型。

| 东西 | 说明 |
| --- | --- |
| Python 3.13 | 用 uv 建环境，见「安装」 |
| 识别模型（约 240 MB） | 见下一节 |

识别引擎 sherpa-onnx 随 `requirements.txt` 一起装好，不用单独处理。AI 整理是可选的，没有 key 也能正常听写。

## 模型

本地识别必须有模型，程序不自带。以下为快速模型目录布局，Silero VAD 文件仅兼容旧配置。

| 文件 | 说明 |
| --- | --- |
| `model.int8.onnx` | SenseVoiceSmall，约 240 MB |
| `tokens.txt` | 词表 |
| `silero_vad.onnx` | 旧版语音活动检测，新版按能量切段 |

已有模型时，在「设置 → 识别」选择模型目录并应用。首次使用可以点击「下载或补齐模型」获取基础模型。预览、千问 CPU 和 CUDA 权重分别放在同一目录的子目录中，见[下载链接和目录布局](docs/models.md)。普通安装沿用当前用户的选择，便携模式单独配置。

下载地址写在 `app/config.py` 的 `MODEL_ASSETS`，主源和镜像各一份。

**离线机器**：先在能联网的机器上把三个文件下好，拷到同一目录，再在识别页选择该目录。

## 用法

- 按下热键时记录前台窗口与焦点控件，上屏前复核。遇到已识别的密码框、部分输入或结果不明时，不自动复制或重发。先检查原框，必要时从托盘「复制上一段定稿」。最近提交的定稿保留在内存中，退出时释放。「整理上一段」仍使用原文。
- 「听写完成后」可以选择上屏方式。「自动上屏」单独决定是否等待浮窗确认。
  - **智能上屏**默认优先向标准 Windows Unicode EDIT 整段插入，支持撤销，不使用剪贴板。其他控件短句模拟键盘，满 80 个字符或含换行时会先询问是否临时复制供手动粘贴。短句明确未输入时（如焦点改变或超过容量）会尝试复制全文并提示。
  - **模拟键盘**只提交键盘事件，不读写剪贴板，托盘复制定稿也会停用。遇到换行、输入失败等情况保留定稿，切换模式后可手动复制。
  - **整段粘贴**临时使用剪贴板，向核实过的标准编辑框发送一次粘贴消息。其他应用请先确认输入位置，在提示后 30 秒内自行粘贴。网页内多个输入框可能共用一个窗口句柄，无法仅凭句柄识别网页密码框或确认输入已完整显示。
- 临时粘贴只接受空剪贴板或可恢复的纯文本。在标准框粘贴完成或手动粘贴期限结束后，仅当剪贴板仍归鲸尾且序号未变时尝试恢复。剪贴板被占用或程序异常退出可能导致恢复失败。短句回退和托盘复制是普通复制。剪贴板历史或跨设备同步可能留下副本，恢复原内容无法撤回。
- Esc 可取消录音、识别或待确认的结果。已发出的在线请求无法撤回，取消后丢弃迟到结果。
- TLS 验证失败时不会关闭证书校验。调试归档默认关闭，只为成功识别的录音保存 WAV 和 JSON，关闭后不删除旧记录。

- 短按开始、再按结束。按住至少 350 毫秒，松开结束。可在设置中单选一种或并用。点击“应用”后设置窗口保持打开。
- 托盘图标右键：开始/停止听写、设置、词典管理、打开日志、生成诊断报告、以管理员身份重启、重新加载模型、关于、退出
- [GPUI 设置](experiments/gpui-overlay/README.md#常用设置) 已包含听写方案、本地识别、文字整理、模型服务、词库、调试和隐私选项。词库、整理上一段和关于页也在同一窗口打开。

## 流式预览与分段定稿

在「设置 → 识别 → 定稿引擎」选择快速模型、千问 CPU 或千问 CUDA 0.6B / 1.7B，点击「应用」。识别页显示引擎状态。CUDA 首次启动需预热，期间由 CPU 接手。详见[可选 CUDA 试用组件](docs/cuda-trial.md)。

- 若需使用 [Qwen3-ASR 0.6B INT8](https://k2-fsa.github.io/sherpa/onnx/qwen3-asr/pretrained.html) 定稿，把 `conv_frontend.onnx`、`encoder.int8.onnx`、`decoder.int8.onnx` 和 `tokenizer/` 放入 `models/qwen3-asr/`，在“识别”页启用。默认不加热词。
- 使用 [X-ASR 480 ms INT8](https://k2-fsa.github.io/sherpa/onnx/x-asr/index.html) 时，把 `encoder.int8.onnx`、`decoder.onnx`、`joiner.int8.onnx` 和 `tokens.txt` 放进 `models/x-asr/`。在“识别”里选择流式预览。缺少文件或加载失败则使用 SenseVoice。
- X-ASR 只负责浮窗预览。按下开始后，后台每积累 12.2 秒音频，在第 8 至 11 秒寻找相对安静的切点，将前段交给定稿模型，余下音频继续累积。松开后处理剩余部分，原文一次性上屏。没有静音也会切分，可能影响跨段术语。
- 千问某一段无有效文本或解码异常时，用快速模型重新识别该段。预览不会直接覆盖全文。
- 「文字整理」里的数字转换默认关闭。开启后可转换计量、日期、百分比、编号、模型大小和版本号，例如「一点五b → 1.5b」「版本升级到一点二点五 → 版本升级到1.2.5」。没有单位或上下文的「一点五」、约数和成对引文会尽量保留。
- 开发验证可运行 `python -m unittest discover -s tests -p "test_*.py"`。三套模型就绪后，用 `python -m tests.replay_local 文件.wav` 按原速测预览与收尾耗时，不访问麦克风或剪贴板。

## 词库

| 用途 | 位置 | 行为 |
| --- | --- | --- |
| 仓库示例 | [docs/dict.example.txt](docs/dict.example.txt) | 仅供参考，程序不读取，构建时不复制 |
| 随程序携带 | 可执行文件旁的 `dict.txt`，开发时在项目根目录 | 没有个人词库时默认选用，移动整个程序目录时会一同带走 |
| 当前 Windows 用户 | `%APPDATA%\jksword\cetoura\dict.txt` | 打包版优先选用已有的用户词库。手动切换后记住选择，程序目录只读时使用用户词库 |

**发布包不含任何词典文件。** 首次使用时在选中的位置创建空文件。已有词典保留原样，切换位置不会自动复制、合并或覆盖。分享程序请使用全新构建目录。升级旧版源码前，如已修改 Git 原先跟踪的 `dict.txt`，先把它备份到仓库外，升级后再放回所选位置。

切换时若有可补充的词条，程序会列出两边各自新增的数量。选“只切换位置”保留两边的词条，选“合并并切换”将双方缺少的词条各补一次，选“取消”返回草稿。合并会把本机独有的词条写入便携目录，请留意共享设备上的隐私。相同匹配条件指向不同写法时各自保留。注释不跨文件复制，之后不会后台同步。

在“浮窗与词库”中选择位置并点击“应用”。管理当前词库时，添加、修改和删除词条会直接写入当前文件。可预览导入 UTF-8 或 UTF-16 文本的首列普通词条。普通中文词同音替换需单独开启。手写规则每行一条，`#` 开头为注释。

```text
错误写法=>正确写法
词条|读音
```

`=>` 是直接替换，最长匹配优先；`|` 给出读音，识别结果里同音的汉字串会换成该词条。

## 听写引擎

在「设置 → 听写方案」或「识别 → 管理方案」里添加、编辑或删除配置。选中方案后，点击「应用」或「确定」后生效。取消会丢弃未应用的更改。

- 本地默认沿用「识别」页参数。添加本地配置可以指定另一套相同格式的模型目录。
- 百炼方案需要对应地域的 API Key。北京默认使用共享域名，可展开填写业务空间 ID。新加坡需填写业务空间 ID。千问 3.1 Flash 非流式在录音结束时一次提交，最长 5 分钟。千问可选保留方言，模型仍可能整理口语。
- 千问 3.1 Flash 流式和 FunASR 实时会边录边上传，从服务端接收预览和定稿。流式可能更贵，取消无法撤回已上传的音频。见[在线听写说明](docs/online-asr.md)。
- OpenAI 兼容转写支持本机服务和云端服务。填写含 /v1 的基础地址、模型 ID 和可选密钥。服务应支持 multipart 的 /audio/transcriptions 并返回 JSON 的 text 字段。只在可信内网使用明文 HTTP。
- 非流式方案可使用本地预览，录音中取消不会上传。在线失败可选择用本地模型重识别。
- 听写连接测试经确认后发送一秒合成静音，可能产生费用。可切换页面、取消测试或关闭窗口。密钥明文保存在设置目录的 `.env`，请勿分享。
- 在「文字整理」为每套听写方案选择原文、自然听写或智能整理。自然听写只用本机规则。智能整理可选手动预览或上屏前自动调用指定模型，提取要点只提供预览。详见[三档设置](docs/review-presets.md)。

## AI 整理（可选）

默认不整理。托盘「整理上一段」提供原文和轻度整理两种离线预览。只分段、严格分条、提取要点需单独允许模型服务并点击「生成预览」。可设置常用档位，各引擎的自动处理另行设置。local 模式需要本机运行兼容 Chat Completions 的文本模型服务。见[五档整理与隐私说明](docs/review-presets.md)。

选择 qwen 可用百炼文本模型。填写地域、业务空间 ID（北京可选）和独立的 API Key，默认使用 qwen3.7-flash 并关闭思考。保存后同一业务空间的密钥可留空沿用。

源码运行时可在项目根目录的 `.env` 中配置密钥。此文件不提交。

```text
DEEPSEEK_API_KEY=你的key
OPENCODE_GO_API_KEY=你的key
```

依次读取进程环境变量、`.env` 和 DSH 凭据。模板见 `.env.example`。

## 打包

在 Windows 中准备好 Rust MSVC 工具链和 Windows SDK，使用同一版本的主程序与设置组件。

```powershell
cargo build --locked --manifest-path experiments/gpui-overlay/Cargo.toml --bins
if ($LASTEXITCODE) { throw 'Settings build failed' }
$target = (cargo metadata --no-deps --format-version 1 --manifest-path experiments/gpui-overlay/Cargo.toml | ConvertFrom-Json).target_directory
pwsh -File build.ps1 -NoModels -SettingsExe (Join-Path $target 'debug\cetoura-settings.exe')
```

不传 `-SettingsExe` 时，打包脚本会先构建 GPUI 设置和浮窗。已指定设置程序时，默认从同一目录复制浮窗，可用 `-OverlayExe` 单独指定。

主程序优先使用旁边的 [GPUI 浮窗](experiments/gpui-overlay/README.md)。组件缺失、启动失败或中途退出时，切换至 Win32 分层窗口。识别、上屏和剪贴板操作始终由主程序负责。

输出 `dist\cetoura\`，已有同名目录时另建带时间戳的目录。公开分发使用默认无模型包，附带 [models.md](docs/models.md)。不分发个人配置、词库、凭据或模型权重。
本机多模型测试可用 `pwsh -File build.ps1 -ModelRoot .\models`，根目录准备 SenseVoice 和 VAD 三个文件，另在 `qwen3-asr/` 放置 [sherpa-onnx 版千问](https://k2-fsa.github.io/sherpa/onnx/qwen3-asr/pretrained.html) 的三个 ONNX 文件及 tokenizer 目录。识别页可选千问定稿和热词，如需使用右 Alt 和随包可用的千问定稿、X-ASR 预览，可追加 `-Trial`。

## 隐私

- 本地引擎不上传音频，服务定稿向配置地址发送音频
- 默认不存录音、不在日志里写识别文本
- 在「调试与语料」开启归档后，录音、识别结果和导出清单保存在配置目录下的 `debug-sessions`。普通打包版跨版本共用同一份历史，关闭保存不会清除历史。
- 默认听写无需联网。下载模型需要网络，在线 API 清理和手动生成预览会发送文字

打包版默认把 `config.json` 和 `.env` 放在 `%APPDATA%\jksword\cetoura`，便于换目录升级。可在程序旁创建空文件 `portable.flag` 后重启，独立保存设置。词库位置单独选择。详见[数据和升级](docs/trial-0.0.4.md#数据和升级)。

## 目录

```text
app/          源码
tests/        离线自检脚本
assets/       图标
docs/         使用示例、测试记录与验证计划
.env.example  本地配置模板
```

## 许可

MIT，见 [LICENSE](LICENSE)。第三方组件见 [THIRD_PARTY.md](THIRD_PARTY.md)。
