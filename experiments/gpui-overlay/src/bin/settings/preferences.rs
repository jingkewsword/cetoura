use super::*;

fn controls() -> Div {
    div().flex().items_center().gap(px(8.))
}

fn group() -> Div {
    div().flex().flex_col().gap(px(10.)).py(px(14.))
}

impl Editor {
    fn microphone(&self, cx: &mut Context<Self>) -> Div {
        let selected = self.draft.device as usize;
        let device = self
            .draft
            .devices
            .get(selected)
            .cloned()
            .unwrap_or_else(|| "系统默认".into());
        let toggle = self
            .button("select-device", cx, |s, _| {
                s.selecting_device = !s.selecting_device
            })
            .px(px(12.))
            .h(px(34.))
            .text_size(px(14.))
            .text_color(rgb(ACCENT))
            .border_color(rgb(LINE))
            .hover(|s| s.bg(rgb(TINT)))
            .child(if self.selecting_device {
                "收起列表"
            } else {
                "选择麦克风"
            });
        div()
            .child(row("麦克风", device, toggle))
            .when(self.selecting_device, |el| {
                let devices = self.draft.devices.iter().enumerate().map(|(i, label)| {
                    self.button(format!("device-{i}"), cx, move |s, _| {
                        s.draft.device = i as i32;
                        s.selecting_device = false;
                        s.notice = None;
                    })
                    .justify_start()
                    .text_size(px(14.))
                    .px(px(10.))
                    .py(px(6.))
                    .hover(|s| s.bg(rgb(0xeff4fd)))
                    .when(i == selected, |s| s.bg(rgb(TINT)).text_color(rgb(ACCENT)))
                    .child(div().min_w_0().child(label.clone()))
                });
                el.child(
                    div()
                        .id("microphones")
                        .flex()
                        .flex_col()
                        .max_h(px(184.))
                        .overflow_y_scroll()
                        .mb(px(12.))
                        .children(devices),
                )
            })
    }

    pub(super) fn dictate(&mut self, window: &mut Window, cx: &mut Context<Self>) -> Div {
        let hotkey = self.field("hotkey", "right ctrl", false, window, cx);
        let seconds = self.field("max_seconds", "120", false, window, cx);
        let explain = match self.draft.mode.as_str() {
            "hold" => "按住热键开始录音，松开结束。",
            "toggle" => "按一下开始录音，再按一下结束。",
            _ => "短按一次开始，再按一次结束。按住 0.35 秒以上，松开即可结束。",
        };
        let keys = group()
            .child(
                controls()
                    .child(div().flex_1().min_w_0().child(hotkey))
                    .child(self.command("record_hotkey", "录制热键", cx))
                    .child(self.command("selftest", "按键自检", cx)),
            )
            .child(hint(
                "录制时请同时按住组合键。按键自检可检查左右键是否被正确识别。",
            ))
            .child(divider())
            .child("触发方式")
            .child(self.choices(
                "mode",
                |s| &mut s.mode,
                &[
                    ("hybrid", "短按与长按并用"),
                    ("hold", "仅按住"),
                    ("toggle", "仅切换"),
                ],
                cx,
            ))
            .child(hint(explain));
        let recording = panel()
            .child(self.microphone(cx))
            .child(divider())
            .child(row(
                "最长录音时间（秒）",
                "可设为 5 至 600 秒。千问录完上传模式最多支持 300 秒。",
                div().w(px(92.)).child(seconds),
            ));
        let output = panel()
            .child(self.switch(
                "自动上屏",
                "关闭后点浮窗确认。无法直接输入时会复制全文并提示。",
                |s| &mut s.paste,
                cx,
            ))
            .child(divider())
            .child(row(
                "运行权限",
                self.draft.admin_status.clone(),
                self.command("restart_admin", "以管理员身份重启", cx),
            ))
            .child(
                hint("普通权限下，向管理员窗口输入可能受限。提示已复制时可按 Ctrl+V。").pb(px(14.)),
            );
        div()
            .child(section("唤醒热键").child(panel().child(keys)))
            .child(section("录音").child(recording))
            .child(section("听写完成后").child(output))
    }

    pub(super) fn recognize(&mut self, window: &mut Window, cx: &mut Context<Self>) -> Div {
        let folder = self.field("model_dir", "本地听写模型目录", false, window, cx);
        let threads = self.field("num_threads", "2", false, window, cx);
        let profile = panel()
            .child(row(
                "所选方案",
                self.draft.profile.clone(),
                self.link("engine", "管理方案", cx),
            ))
            .child(divider())
            .child(row(
                "运行状态",
                self.draft.status.clone(),
                self.command("refresh_status", "刷新状态", cx),
            ));
        let details = match self.draft.backend.as_str() {
            "cuda06" => "千问 0.6B 约需 2 GiB 显存。CUDA 不可用时改用 CPU。",
            "cuda17" => "千问 1.7B 约需 4.3 GiB 显存。CUDA 不可用时改用 CPU。",
            "cpu" => "使用千问 0.6B INT8。缺少千问模型时改用快速模型。",
            _ => "使用 SenseVoice 快速定稿，不使用千问热词。",
        };
        let engine = group()
            .child(self.choices(
                "backend",
                |s| &mut s.backend,
                &[
                    ("fast", "快速 CPU"),
                    ("cpu", "0.6B CPU"),
                    ("cuda06", "0.6B CUDA"),
                    ("cuda17", "1.7B CUDA"),
                ],
                cx,
            ))
            .child(hint(details))
            .when(self.draft.backend != "fast", |el| {
                el.child(divider())
                    .child("千问热词")
                    .child(self.field("qwen_hotwords", "Rust, GitHub", false, window, cx))
                    .child(hint(
                        "仅千问 CPU 模型使用，包括从 CUDA 回退时。用逗号分隔，最多 256 字节。",
                    ))
            });
        let model = panel()
            .child(
                group()
                    .child("默认模型目录")
                    .child(
                        controls()
                            .child(div().flex_1().min_w_0().child(folder))
                            .child(self.command("browse_model", "浏览…", cx)),
                    )
                    .child(hint(
                        "基础模型与可选的 X-ASR、千问模型共用此目录。听写方案单独指定的目录优先。详见随包 models.md。",
                    ))
                    .child(
                        controls()
                            .flex_wrap()
                            .child(self.command("download_models", "下载或补齐模型", cx))
                            .child(hint("SenseVoice 和 Silero VAD 共约 240 MB")),
                    ),
            )
            .child(divider())
            .child(group().child("识别语言").child(self.choices(
                "language",
                |s| &mut s.language,
                &[
                    ("auto", "自动识别"),
                    ("zh", "中文"),
                    ("en", "英文"),
                    ("yue", "粤语"),
                    ("ja", "日文"),
                    ("ko", "韩文"),
                ],
                cx,
            )))
            .child(divider())
            .child(row(
                "CPU 线程数",
                "可设为 1 至 16。",
                div().w(px(92.)).child(threads),
            ));
        let preview = if self.draft.stream_available {
            self.switch(
                "使用 X-ASR 流式预览",
                "每 480 毫秒处理一段语音。关闭后使用 SenseVoice。",
                |s| &mut s.stream_preview,
                cx,
            )
        } else {
            hint("当前目录的 x-asr 文件不全，将使用 SenseVoice 预览。更换目录后请先应用。")
                .py(px(14.))
        };
        div()
            .child(
                section("听写方案")
                    .child(profile)
                    .when(self.draft.remote, |el| {
                        el.child(warning(if self.draft.active().streaming() {
                            engines::STREAMING_NOTICE
                        } else {
                            "结束录音后会将整段音频发给识别服务，可能产生费用。"
                        }))
                    }),
            )
            .child(section("本地定稿引擎").child(panel().child(engine)))
            .child(section("本地模型").child(model))
            .child(
                section("本地预览模型")
                    .child(panel().child(preview))
                    .when(self.draft.active().streaming(), |el| {
                        el.child(hint("当前方案直接使用流式服务返回的文字预览。"))
                    })
                    .when(!self.draft.partial_enabled, |el| {
                        el.child(hint("实时显示已关闭，可在「浮窗与词库」中开启。"))
                    }),
            )
    }

    pub(super) fn overlay(&mut self, _window: &mut Window, cx: &mut Context<Self>) -> Div {
        let d = &self.draft;
        let display = panel()
            .child(self.switch(
                "在屏幕底部显示浮窗",
                "录音和识别时显示当前状态。",
                |s| &mut s.overlay_enabled,
                cx,
            ))
            .child(divider())
            .child(self.switch(
                "实时显示听写内容",
                if d.active().streaming() {
                    "流式方案使用服务返回的文字。关闭实时显示仍会上传音频。"
                } else {
                    "可在识别页切换本地预览模型。"
                },
                |s| &mut s.partial_enabled,
                cx,
            ));
        let location = group()
            .child("存储位置")
            .when(d.portable_available, |el| {
                el.child(self.choices(
                    "dict_location",
                    |s| &mut s.dict_location,
                    &[("user", "当前 Windows 用户"), ("portable", "随程序携带")],
                    cx,
                ))
            })
            .when(!d.portable_available, |el| {
                el.child(hint("程序目录不可写，使用当前 Windows 用户的词库。"))
            })
            .child(hint(if d.dict_location == "portable" {
                d.dict_portable_path.clone()
            } else {
                d.dict_user_path.clone()
            }))
            .when(d.portable_available, |el| {
                el.child(hint(
                    "点「应用」或「确定」切换位置。可选择合并一次，之后两份词库各自保存。",
                ))
            });
        let dictionary = panel()
            .child(location)
            .child(divider())
            .child(row(
                "词条管理",
                if d.dict_location != self.saved.dict_location {
                    "位置尚未切换。要管理新位置的词库，请先应用更改。"
                } else {
                    "添加、编辑或导入词条。"
                },
                self.command("manage_words", "管理当前词库", cx),
            ))
            .child(divider())
            .child(self.switch(
                "普通中文词也按同音替换",
                "可能误改读音相同的常用词。",
                |s| &mut s.homophones,
                cx,
            ));
        div()
            .child(section("听写胶囊").child(display))
            .child(section("个人词库").child(dictionary))
    }

    fn purge_button(&self, cx: &mut Context<Self>) -> Stateful<Div> {
        self.command("purge_archive", "清空全部归档", cx)
            .text_color(rgb(0xb33922))
    }

    pub(super) fn debug(&mut self, window: &mut Window, cx: &mut Context<Self>) -> Div {
        let timing = panel()
            .child(self.switch(
                "保存听写分段耗时",
                "应用后跨重启保留。每次在本机记录时间、随机编号、模式、结果类别、回退和耗时，不上传。不含录音或文字，不会打开录音归档和原文日志。",
                |s| &mut s.log_timing,
                cx,
            ))
            .child(divider())
            .child(row(
                if self.saved.log_timing { "当前已开启" } else { "当前已关闭" },
                "统计已保存的记录。发送耗时从停止请求算到系统输入调用返回，包含手动确认等待，无法确认屏幕何时显示。",
                self.command("timing_summary", "查看耗时统计", cx),
            ))
            .child(divider())
            .child(row(
                "耗时日志",
                self.draft.timing_path.clone(),
                self.command("open_timing", "打开目录", cx),
            ))
            .child(hint("每份最多 1 MiB，另保留 3 份旧文件。关闭后停止新增，历史保留。退出后可删除 timing.jsonl 及其 .1 到 .3 备份。记录时间可与其他日志关联。").pb(px(14.)));
        let keep = self.field("debug_keep", "100", false, window, cx);
        let capture = panel()
            .child(self.switch(
                "保存最近的录音和识别结果",
                "开启后保存录音、识别原文和处理结果。关闭后保留已有记录。",
                |s| &mut s.debug_capture,
                cx,
            ))
            .child(divider())
            .child(row(
                "保留条数",
                "可设为 10 至 500 条。保存新录音时会自动删除超出的最旧记录。",
                div().w(px(92.)).child(keep),
            ));
        let archive = panel()
            .child(row(
                "已存录音",
                self.draft.archive_status.clone(),
                self.command("refresh_status", "刷新统计", cx),
            ))
            .child(divider())
            .child(row(
                if self.draft.archive_shared {
                    "归档目录 · 当前 Windows 用户的各版本共用"
                } else {
                    "归档目录 · 随当前配置保存"
                },
                self.draft.archive_path.clone(),
                self.command("open_archive", "打开归档目录", cx),
            ))
            .child(divider())
            .child(row(
                "导出清单",
                "manifest.jsonl 包含识别文字和元数据，不含录音。",
                self.command("export_archive", "导出清单", cx),
            ))
            .child(divider())
            .child(row(
                "删除归档",
                "清空上方目录的录音、识别结果和清单，包括旧版本留下的记录。",
                self.purge_button(cx),
            ));
        div()
            .child(section("本机耗时统计").child(timing))
            .child(section("录音归档").child(capture))
            .child(section("管理归档").child(archive))
    }

    pub(super) fn privacy(&mut self, _window: &mut Window, cx: &mut Context<Self>) -> Div {
        let storage = panel()
            .child(self.switch(
                "在日志中记录识别文本",
                "默认只记录时长、字数和运行信息。开启后，识别文本也会写入 logs/app.log。",
                |s| &mut s.log_transcript,
                cx,
            ))
            .child(divider())
            .child(row(
                "录音归档",
                "关闭「调试与语料」中的保存开关会保留历史归档。清空归档不会删除运行日志。",
                self.purge_button(cx),
            ));
        let privacy = group()
            .child("录音与文字")
            .child(hint("默认在本机识别，录音只保留在内存中。最近一次成功听写的文字留在内存中供手动整理，退出时释放。直接上屏不改剪贴板，无法直接输入时会复制全文并提示。"))
            .child(divider())
            .child("联网与模型服务")
            .child(hint("千问流式方案可单独开启在线热词。词条明文保存在本机配置中，开启后随听写请求发送给百炼。个人词库和本地千问热词不会作为在线热词上传。"))
            .child(hint("在线听写的流式方案从录音开始就联网并上传音频，取消录音无法撤回已上传的部分。其他在线方案在录音结束后整段上传。测试连接经确认后会发送合成静音或固定短句，可能产生费用。"))
            .child(hint("智能整理选择上屏前自动处理时，会发送听写文字和附加偏好给指定模型。自然听写和手动轻度整理不调用文字服务。"))
            .child(hint("手动整理使用模型服务时，点击生成预览才会发送本段文字。本机模式只连接本机地址。下载基础模型会访问 Hugging Face 或 hf-mirror。"))
            .child(divider())
            .child("本机文件")
            .child(hint("「调试与语料」可另开耗时日志，仅保存在本机，不进诊断报告。它不改变在线听写发送的内容。"))
            .child(hint("打包版默认把 config.json 和 .env 保存在 %APPDATA%\\jksword\\cetoura。程序目录中有 portable.flag 时，这两个文件随程序保存。"))
            .child(hint("录音和识别结果保存在配置目录下的 debug-sessions。个人词库 dict.txt 的位置单独设置，不改变录音归档位置。"))
            .child(hint("密钥可来自环境变量、本机 .env 文件或 DSH。诊断报告在本机生成，含设备名和路径，分享前请检查。"));
        div()
            .child(section("日志与归档").child(storage))
            .child(section("隐私说明").child(panel().child(privacy)))
            .child(section("关于").child(panel().child(row(
                "Cetoura",
                self.draft.version.clone(),
                self.command("about", "关于与开源许可证", cx),
            ))))
    }
}
