# Cetoura 听写浮窗与设置

主程序通过 [Python 适配器](../../app/gpui_overlay.py) 启动同目录的 `cetoura-gpui-overlay.exe --live`。浮窗只接收状态、文字末尾最多 256 个字符和音量。它不打开麦克风，不启动识别模型，不向前台程序写入文字。单独运行不带参数时可观看内置演示。

## 日常听写

浮窗进程在两次听写间保持隐藏，等待管道消息。开始录音时重新读取前台屏幕和缩放。预览变长时胶囊向两侧展开，达到上限后滚动到文字末尾。上屏成功后约 150 毫秒隐藏，复制提示停留约 3.5 秒。关闭预览后仍会显示待确认文字和失败提示。

标准输入为逐行 JSON，支持 `show`、`level` 和 `hide`。标准输出只回传就绪信号和带序号的按钮事件。主程序忽略过期点击。输入管道关闭后浮窗退出。启动失败或运行中断开时，主程序重建兼容浮窗并恢复当前听写状态。

## 常用设置

同一个 Cargo 工程另有独立的 [cetoura-settings](src/bin/settings/main.rs) 入口。它与主程序通过标准输入输出交换单行 JSON，单独双击不会打开设置。0.0.3 的听写方案、热键、模型目录、密钥、词库位置、归档和隐私选项均由 GPUI 绘制。主程序校验草稿并负责密钥存储、引擎切换、词库合并与系统操作。已保存的密钥不会返回到设置进程。

在本目录执行 `cargo build --locked --bins`。把生成的设置程序绝对路径传给仓库根目录的 `build.ps1 -SettingsExe`，打包时会一并复制同目录的浮窗程序。开发时也可将两个程序放在 launcher.py 旁边。打包时两项组件都会随包分发，未指定组件时自动从源码构建。词库编辑、整理上一段与许可文件在设置窗口内打开。

## 独立演示

在安装了 Rust MSVC 工具链、Visual Studio C++ 生成工具和 Windows SDK 的 Windows 桌面上，进入本目录运行以下命令。首次构建需要下载依赖。项目使用 crates.io 上的 GPUI 快照 `gpui-pre` 和 `gpui-pre-platform` 0.3.16。

```powershell
cargo build --locked
.\target\debug\cetoura-gpui-overlay.exe
```

浮窗出现在启动时前台窗口所在显示器的工作区底部。演示持续约 7.4 秒。

- **正在听**。四根蓝色音量条随模拟音量变化，文字从“明天”逐步增加到“明天下午三点去海边拍日落”。胶囊按文字实际宽度向两边展开。
- **识别中**。音量条消失，胶囊收窄。
- **定稿**。显示“明天下午三点，去海边拍日落。”，右侧对勾变绿。稍后浮窗淡出、隐藏并退出。

点击左侧叉号可提前结束演示。绿色对勾也会结束演示。两者都不会粘贴文字。时间线和文案在 [src/main.rs](src/main.rs)，窗口定位、裁剪和焦点处理在 [src/native.rs](src/native.rs)。

## 验证

在 PowerShell 中运行以下命令。让演示自动结束，不要提前点击关闭。

```powershell
cargo test --locked
if ($LASTEXITCODE -ne 0) { throw 'Tests failed' }
$trace = & .\target\debug\cetoura-gpui-overlay.exe --verify | Out-String
$trace
if ($LASTEXITCODE -ne 0 -or $trace -notmatch 'Listening[\s\S]*Busy[\s\S]*Final[\s\S]*Hidden') {
    throw 'Overlay verification failed'
}
```

单元测试覆盖预览增长、状态切换和负坐标屏幕定位。`--verify` 在演示期间检查原生窗口的位置、可见性、置顶和不激活样式，核对 GPUI 视口与 Windows 客户区尺寸，并采样确认浮窗没有成为前台窗口。三个阶段都进入渲染回调、窗口已隐藏后才输出 `Hidden`。这些检查无法判断像素是否正确，也无法排除采样间隔内的短暂焦点切换。

本地双屏试验在 100% 和 125% 缩放下，用白色测试底板核对了圆角外的透明区域、阴影、中文预览、音量条和定稿画面。向浮窗发送 `WM_MOUSEACTIVATE` 得到 `MA_NOACTIVATE`。在 125% 屏幕上向绿色对勾发送鼠标消息后，程序提前退出，前台窗口仍为原窗口。

日常模式可用合成语音回放验证识别和待确认文字，在确认前退出浮窗组件可检查兼容窗口接管。还需在不同缩放的屏幕上用实体鼠标和键盘验证连续操作与真实输入框焦点。
