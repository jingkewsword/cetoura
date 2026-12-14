# Cetoura 胶囊浮窗实验

这是一个独立的 Windows 桌面程序。它用 Rust 和 GPUI 重现 [Python 浮窗](../../app/pillwin.py)的单轮听写体验。程序只播放内置的模拟事件，不打开麦克风，不启动识别模型，也不向前台程序写入文字。

## 常用设置

同一个 Cargo 工程另有独立的 [cetoura-settings](src/bin/settings/main.rs) 入口。它与主程序通过标准输入输出交换单行 JSON，单独双击不会打开设置。常用项由 GPUI 绘制，模型目录、录制热键、密钥等通过“详细设置”移交给主程序。打开详细设置不会提前保存草稿。主程序保留配置校验、写入、引擎切换和词库合并逻辑。

在本目录执行 `cargo build --locked --bin cetoura-settings`。把生成的 EXE 的绝对路径传给仓库根目录的 `build.ps1 -SettingsExe` 即可随包试用。开发时也可将它放在 launcher.py 旁边。未提供组件时仍由原设置窗口接管。设置组件不会替换日常听写浮窗。

## 运行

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

可继续在文本编辑器中复核实际输入。启动程序后切回编辑器并持续打字，检查按键是否全部落入编辑器，再单独试点取消与确认。尚未验收实体鼠标和键盘连续操作、长文本截断、运行中跨屏移动或真实听写接入。
