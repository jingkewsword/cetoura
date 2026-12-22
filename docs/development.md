# 0.0.8 开发入口

在仓库根用已安装 requirements.txt 的 Python 和 PowerShell 7。首次分别构建两个界面。此后只运行改过的一侧。

|改动|命令|
|---|---|
|Python| `python tools/dev.py python --check` 检查，去掉 `--check` 启动源码常驻 |
|设置| `python tools/dev.py settings` |
|浮窗| `python tools/dev.py overlay` |
|整包| `python tools/dev.py full -NoModels -Name cetoura-0.0.8-local` |

单端命令从 Cargo 工程目录调用 locked 单 bin，读取 Cargo 实际输出路径，复制至 .tmp-run/dev。常驻源码启动前逐端核对源码、资源和二进制摘要，缺失或落后会提示重建；协议变更需同步修改两端并重启。源码配置、便携词库与运行日志在该临时目录，模型可设 CETOURA_MODEL_ROOT。开发目录不会隔离系统热键、设备、剪贴板、环境凭据和单实例锁，日用运行中请使用 --help 或隔离测试。不要把个人配置复制进开发目录。

完整入口依次检查两端增量，再将匹配组件交给原 build.ps1 生成新的 dist 目录。仍可单独执行 build.ps1。开发副本不用于交付，不会替换日用程序。

## 本机控制台

成品用 Windows x64 控制台程序 `cetoura-cli.exe`，无需另装 Python。保留完整目录和文件名，主程序与控制台共用 `_internal`，控制台不导入 GUI 或识别模型。只有 start 会启动编译时指定的同目录主程序（默认 cetoura.exe，自定义构建对应 -Name 加 .exe）。若 0.0.7 或另一目录已占用单实例锁，start 拒绝，其他命令不会转去控制它。源码开发用同一虚拟环境的 `python app/control.py`，源码 start 需要前面两端已建好。

在 PowerShell 7 的任意工作目录运行，将下方路径改为实际位置。

```powershell
$cli = 'D:\语音工具 008\cetoura-cli.exe'
& $cli start
& $cli status
& $cli load
& $cli wav '.\样例 01.wav' > raw.txt
& $cli latest > recent.txt
Get-Content -Raw -Encoding utf8 raw.txt | & $cli format > local.txt
& $cli release
& $cli quit
```

使用 PowerShell 7 的 UTF-8 输入输出。结果去标准输出，错误去标准错误。0 完成，2 参数或输入错误，3 文件或实例不存在或冲突，4 忙、不可取或需先处理草稿，5 超时或中止，6 协议或本地任务失败。超时后先查状态，不自动重试有副作用的命令。运行中可查 state、task、loaded、loading、cuda、game。load 复用本机引擎及原有回退；release 关闭引擎和待机进程，不改方案，随后可重新加载。游戏模式下的 standby 仍有子进程。启动和退出仍遵守程序自己的首次设置、热键、模型和保存设置。

wav 仅向本机实例传入文件字节，限 40 MiB、600 秒、8–48 kHz 单声道 16 位 PCM，返回识别原稿。已有 --wav 是单独创建临时引擎的离线检查。format 接收最多 4096 字 UTF-8 文本，沿用当前格式、个人词库和本地规则偏好。两者不上屏、不走在线服务、不改最近结果、不归档。latest 只取内存中三分钟内允许复制的已提交定稿，不代表目标收到，不回查历史。逐字输入模式不可取。180 秒从进入投递时算，过期后即使「整理上一段」仍有原稿，latest 也返回 4。清除托盘定稿会同时清除这两份内存文本。输出文件由调用方自行保管。

管道拒绝远程客户端，双方核对 Windows 用户、登录、会话和提升状态，客户端核对服务进程路径；同登录同权限的其他程序也能请求最近定稿，请仅在可信环境使用。消息仅允许固定动作和带期限的编号。录音、设置窗口、待处理录音等保护期间拒绝变更。release 和 quit 还需等待定稿恢复窗口结束。真人起录可中止文件任务，已开始的单片识别可能先完成。命令不会强杀托盘。
