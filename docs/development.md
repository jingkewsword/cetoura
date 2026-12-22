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
