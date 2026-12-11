# cetoura

Windows 上的本地语音输入。按住右 Ctrl 说话，松开后文字粘贴到当前窗口。识别在本机 CPU 完成。

当前只做本地快捷键听写。之后计划支持在线转写、本地音频文件的识别与整理。

## 名字

鲸的尾鳍划开水面，留下一道痕——像笔尖划过纸。**鲸尾的笔**，说的就是这件事。

拉丁语里，鲸鱼座尾部的那颗星叫 **Cauda Ceti**，直译就是「鲸之尾」。

`cetoura` 由两个希腊词拼成：`ketos`（鲸）+ `oura`（尾）。取这个名字，是想让工具的产出像那道尾迹——轻、快、留得下来。

## 安装

```powershell
uv venv .venv --python 3.13
uv pip install --python .venv\Scripts\python.exe -r requirements.txt
.venv\Scripts\python.exe -m app.main
```

需要 Windows 10/11 64 位、Python 3.13、一个麦克风。

## 需要自己准备什么

程序不附带模型。

| 东西 | 说明 |
| --- | --- |
| Python 3.13 | 用 uv 建环境，见「安装」 |
| 识别模型（约 240 MB） | 见下一节 |

识别引擎 sherpa-onnx 随 `requirements.txt` 一起装好，不用单独处理。AI 整理是可选的，没有 key 也能正常听写。

## 模型

识别必须有模型，程序不自带。三个文件放在同一个目录：

| 文件 | 说明 |
| --- | --- |
| `model.int8.onnx` | SenseVoiceSmall，约 240 MB |
| `tokens.txt` | 词表 |
| `silero_vad.onnx` | 语音活动检测 |

三种取得方式，任选一种：

1. **已有**：启动时弹向导，选那个目录。
2. **装了 DSH（DeepSeek Harness）且下过这套模型**：自动复用，不用再下一次。
3. **都没有**：设置 → 识别 → 「下载 / 补齐模型」，或手动从下载页取。

下载地址写在 `app/config.py` 的 `MODEL_ASSETS`，主源和镜像各一份。

**离线机器**：先在能联网的机器上把三个文件下好，拷到同一目录，再在向导里指过去。

## 用法

- 按住右 Ctrl 说话，松开上屏；可在设置里改成「按一下开始、再按一下结束」
- 托盘图标右键：开始/停止听写、设置、词典管理、打开日志、生成诊断报告、以管理员身份重启、重新加载模型、关于、退出
- 设置分六页：听写、识别、浮窗与词库、AI 整理、调试与语料、隐私

## 词库

`dict.txt`，一行一条，`#` 开头为注释：

```text
错误写法=>正确写法
词条|读音
```

`=>` 是直接替换，最长匹配优先；`|` 给出读音，识别结果里同音的汉字串会换成该词条。

## AI 整理（可选）

默认关闭。开启后识别文本会发往所配置的模型服务；关闭则完全不联网。

key 放在项目根目录的 `.env`，不提交：

```text
DEEPSEEK_API_KEY=你的key
OPENCODE_GO_API_KEY=你的key
```

优先级：进程环境变量 > `.env`。模板见 `.env.example`。

## 打包

```powershell
pwsh -File build.ps1
```

输出 `dist\cetoura\`，整个文件夹拷走即可运行。

## 隐私

- 识别在本机完成，音频不上传
- 默认不存录音、不在日志里写识别文本
- 只有手动开启「调试与语料」，最近若干条才会写到程序目录的 `.local\`
- 关闭 AI 整理后不联网

程序不写注册表、不装服务，默认只写自己所在的目录。

## 目录

```text
app/          源码
tests/        离线自检脚本
assets/       图标
dict.txt      示例词库
.env.example  本地配置模板
```

## 许可

MIT，见 [LICENSE](LICENSE)。第三方组件见 [THIRD_PARTY.md](THIRD_PARTY.md)。
