# Windows 与浏览器整段上屏实验

**研究范围。** 本研究基于已合入的 #17，只增加离线探针。鲸尾作为独立进程，凭窗口句柄无法调用第三方 Electron 的宿主方法，也无法据此确定网页里的焦点和选区。只有掌握编辑器或拥有明确授权的适配接口，才值得继续验证无剪贴板整段写入。

## 受控网页能做到什么

在 Windows 上运行同一份[合成页](../experiments/browser_delivery/fixture.html)和[断言脚本](../experiments/browser_delivery/probe.cjs)。无头 Chromium 151.0.7922.34 使用 Playwright Core 1.66.0 的 [keyboard.insertText](https://playwright.dev/docs/api/class-keyboard#keyboard-insert-text)。隐藏 Electron 45.7.0（Chromium 156.0.8078.129）由自己的主进程调用 [webContents.insertText](https://www.electronjs.org/docs/latest/api/web-contents#contentsinserttexttext)。每端 16 例，结果一致。

| 条件 | 实际结果 |
| --- | --- |
| 普通框选中「首old尾」中的 old | 插入「鲸🐋xyz」后两侧保留，一次撤销恢复原值 |
| textarea 写入「鲸尾中文🐋」重复 500 次 | 3000 个 UTF-16 码元逐字一致，一次撤销清空 |
| 空白 contenteditable | 中英文与表情完整插入，一次撤销清空 |
| maxlength=5，提交 6 个码元 | 只留下「鲸🐋xy」，可一次撤销。接口完成无法证明收全 |
| 标准密码框、预检时已换框或选区已移动 | 由合成页主动阻止调用，内容不变。未证明引擎会拒绝向密码框写入 |
| 预检后、调用前移焦到同页第二框 | 全文进入第二框，原框为空 |
| beforeinput 取消，或 input 后脚本清空 | 前者只有 beforeinput，后者两事件齐全。最终都为空 |
| 首次 input 后转焦，或用保留当前值的新节点替换原节点 | 两个整段接口均保留了全文。换节点后原节点身份失效 |

常规写入和截断均记录到一对受信任的 `beforeinput`、`input`，`inputType` 为 `insertText`，没有 `keydown`、`keyup` 或 `paste`。脚本不调用剪贴板接口，未监控系统剪贴板。撤销用页面的一次编辑命令，只断言内容恢复。上述观察局限于当前页和读回时刻，未验证复杂编辑器内部模型或延迟重绘。

另有四个页面内对照。用 [execCommand](https://developer.mozilla.org/en-US/docs/Web/API/Document/execCommand) 分三次写「甲乙丙」，首次 input 后换框会把「乙丙」送进第二框，替换节点则只留下「甲」。一次写入时两例都保留全文。此 API 已弃用，仅用于对照和验证撤销，逐字实验没有模拟真实 Windows 键盘时序。

## 原生控件与重发风险

- [SendInput](https://learn.microsoft.com/en-us/windows/win32/api/winuser/nf-winuser-sendinput) 返回进入系统输入流的事件数。旧版 `7bd52a2` 的历史桌面实验中，同线程等待发送返回后再分发消息，混排、长文与限长三例分别收到 15、500、16 条 WM_CHAR。限长 8 的 EDIT 只留下前 8 字。
- [隐藏 EDIT 探针](../experiments/probe_delivery.py) 保留原样例，去掉桌面抢焦点和鼠标操作。用替身截获每个 UTF-16 码元的按下和释放事件，向自己的隐藏框逐个回放 WM_CHAR。16 个 ASCII 字符仍只留下前 8 个。直接调用 [EM_REPLACESEL](https://learn.microsoft.com/en-us/windows/win32/controls/em-replacesel) 同样截断。#17 预检可拦截，混排和 500 字长文可整段写入并一次撤销。单行框遇换行，智能模式先请求选择，键盘模式拒绝。跨进程测试还会在预检后缩短容量，实收前缀时报告结果不明。
- [恢复探针](../experiments/probe_delivery_recovery.py) 将「定稿」的 4 个事件模拟为只接收前 2 个，再模拟复制失败和用户确认。旧版会再次发送全部 4 个。#17 部分接收后提示先核对，确认不会重发，手动复制失败后仍可找回。原稿和上屏定稿分开保存。事件数无法推断框内字数，尤其可能停在按键对或代理对中间。

## 可交付路径和前提

1. **普通独立进程**。保留 #17 的既有处理。标准 EDIT 可核实选区、容量与样式。网页的多个输入框可共用原生窗口，窗口级复查无法识别同页换框、密码状态或编辑器重建。无可信接口时停止自动尝试，保留人工找回。受控测试无需也不应接入用户的[调试会话](https://developer.chrome.com/blog/remote-debugging-port)。
2. **配合的 Electron 宿主**。宿主掌握 webContents，可显式接入。优先让编辑器在同一事务内复查目标和选区并执行可撤销的替换。只有异步“检查后插入”仍会串框。限制来源、窗口、文档和一次性请求，拒绝导航后迟到的请求，不能向外部开放任意脚本执行。
3. **可选浏览器扩展**。用户主动触发 [activeTab](https://developer.chrome.com/docs/extensions/develop/concepts/activeTab)，配合 [scripting](https://developer.chrome.com/docs/extensions/reference/api/scripting) 在获准页面执行受限适配。通过扩展服务工作线程和 [Native Messaging](https://developer.chrome.com/docs/extensions/develop/concepts/native-messaging) 连接只允许指定扩展的本机宿主。Windows 侧还需登记宿主。校验来源、标签页、帧、文档和请求有效期，拒绝不可见或无权访问的帧。仍需各编辑器提供可撤销接口，不能假定 DOM 赋值等价于编辑事务。[input.ime](https://developer.chrome.com/docs/extensions/reference/api/input/ime) 仅限 ChromeOS。
4. **Windows TSF**。[本线程探针](../experiments/probe_tsf.py) 在新 STA 初始化 COM，创建本线程管理器前后分别调用 [TF_GetThreadMgr](https://learn.microsoft.com/en-us/windows/win32/api/msctf/nf-msctf-tf_getthreadmgr)，本机得到 0x80004005 和 0x00000000，后者有管理器。前者为本次观察，调用者也须处理成功但返回空指针的情况。该接口只取调用线程已有的管理器。要编辑需合法取得[焦点文档](https://learn.microsoft.com/en-us/windows/win32/api/msctf/nf-msctf-itfthreadmgr-getfocus)及上下文，[申请可写编辑会话](https://learn.microsoft.com/en-us/windows/win32/api/msctf/nf-msctf-itfcontext-requesteditsession)，在回调中复查再[按选区插入](https://learn.microsoft.com/en-us/windows/win32/api/msctf/nf-msctf-itfinsertatselection-inserttextatselection)。独立文本服务还涉及[进程内 COM 服务、语言配置与类别注册](https://learn.microsoft.com/en-us/windows/win32/tsf/text-service-registration)。本次没有激活管理器、读取前台文档、注册输入法或扩展。TSF 实写与扩展方案均未实测。

**再验收条件**。选定明确同意接入的宿主或编辑器，在隔离环境证明权限可撤销，敏感和不可核实目标不投递，切框、切页、选区变化与组合输入期间不会误写。验证多行长文、截断、拒收、重绘、单步撤销和迟到响应。宿主应能确认本次事务结果，结果不明时保留定稿并禁止自动补发。通过后再讨论是否接入产品。

## 复测

在独立 Windows 测试环境的仓库根目录运行。Python 3.13 环境需已有项目依赖。浏览器实验使用现成的 Node、Playwright Core、Chromium 和 Electron 测试运行时，无需启动鲸尾。使用临时用户目录，不传入常用浏览器配置或调试地址。

```powershell
python -B -X utf8 -m unittest -v experiments.probe_delivery experiments.probe_delivery_recovery tests.test_native_edit tests.test_delivery
python -I -B -S experiments/probe_tsf.py

# 旧版对照只导出应用源码到新的临时目录
$old = New-Item -ItemType Directory (Join-Path $env:TEMP ([guid]::NewGuid()))
git archive -o "$old/app.zip" 7bd52a2 app
Expand-Archive "$old/app.zip" "$old/source"
Copy-Item experiments/probe_delivery_recovery.py "$old/source/"
python -B -X utf8 "$old/source/probe_delivery_recovery.py" --legacy

# TEST_PLAYWRIGHT、TEST_CHROME 可分别指定 playwright-core 目录和 Chromium 可执行文件
$probe = (Resolve-Path experiments/browser_delivery/probe.cjs).Path
node $probe
# electron 为独立测试运行时，Windows 下等待退出并检查退出码
$probeProfile = Join-Path $env:TEMP ([guid]::NewGuid())
$priorReport = $env:DELIVERY_REPORT
$env:DELIVERY_REPORT = "$probeProfile.json"
try {
    $p = Start-Process electron -WindowStyle Hidden -Wait -PassThru -ArgumentList @("--user-data-dir=`"$probeProfile`"", "`"$probe`"")
    if ($p.ExitCode -ne 0) { throw "Electron probe failed" }
    Get-Content $env:DELIVERY_REPORT
} finally {
    $env:DELIVERY_REPORT = $priorReport
}
```

探针成功时退出码为 0。浏览器结果只含版本、用例、事件类型和长度等，`DELIVERY_REPORT` 可指定新的外部报告文件，已有文件不会被覆盖。
