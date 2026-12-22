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
        let delivery_hint = match self.draft.delivery_mode.as_str() {
            "keyboard" => "逐字模拟键盘，不使用剪贴板。长文可能较慢，换行或输入失败时保留定稿。",
            "paste" => "临时使用剪贴板。标准编辑框直接粘贴，其他常规输入框请在提示后 30 秒内自行粘贴。",
            "smart_paste" => "标准编辑框优先整段插入。其他常规输入框短句模拟键盘，满 80 字或有换行时临时复制并发送一次 Ctrl+V；发送后请核对原框。",
            _ => {
                "标准编辑框优先整段插入。短句用键盘。Chrome、Edge 和 Electron 满 80 字或含换行时临时粘贴一次，其他常规控件单行用键盘，换行再选方式。"
            }
        };
        let output = group()
            .child("上屏方式")
            .child(self.choices(
                "delivery-mode",
                |s| &mut s.delivery_mode,
                &[
                    ("smart", "智能上屏"),
                    ("keyboard", "模拟键盘"),
                    ("paste", "整段粘贴"),
                    ("smart_paste", "智能上屏（长文自动粘贴）"),
                ],
                cx,
            ))
            .child(hint(delivery_hint))
            .child(divider())
            .child(self.switch(
                "上屏失败时自动复制",
                "明确未输入时用定稿替换原剪贴板，直到下次复制。纯键盘模式、密码框或结果不明时不自动复制。第三方应用可能读取。",
                |s| &mut s.copy_on_failure,
                cx,
            ))
            .child(hint("临时粘贴只支持空剪贴板或纯文本，内容未变时尝试恢复。排除 Windows 历史和云同步，第三方剪贴板管理器仍可能读取。"))
            .child(divider())
            .child(self.switch(
                "自动上屏",
                "关闭后点浮窗确认。若上屏不完整，请先核对原框。",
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
        let profile = panel().child(row(
            "当前运行状态",
            format!("{} · {}", self.saved.profile, self.draft.status),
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
            .child(divider())
            .child(self.switch(
                "游戏模式下轻量待机",
                "仅本地 CUDA 生效。预先导入依赖可缩短恢复等待，待机工作集约 500 MiB，私有提交量约 1.2 GiB。关闭后进入游戏模式会完全释放定稿进程。",
                |s| &mut s.cuda_standby,
                cx,
            ))
            .when(self.draft.backend != "fast", |el| {
                el.child(divider())
                    .child("本地千问热词 · 当前方案")
                    .child(self.field("qwen_hotwords", "Rust, GitHub", false, window, cx))
                    .child(hint(
                        "仅本地千问 CPU 定稿使用，包括从 CUDA 回退时。用逗号分隔，最多 256 字节。",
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
                            .child(self.command("download_models", "下载基础模型", cx))
                            .child(hint("约 240 MB，独立保存。校验后可选用，不覆盖当前目录。")),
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
        div()
            .child(section("引擎状态 · 应用后更新").child(profile))
            .when(!self.draft.remote, |el| {
                el.child(section("本地定稿引擎 · 全局").child(panel().child(engine)))
            })
            .child(section("本地模型与识别选项 · 全局").child(model))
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
                    "使用下方本地预览模型，显示结果可能与定稿不同。"
                },
                |s| &mut s.partial_enabled,
                cx,
            ));
        let preview = if d.active().streaming() {
            hint("当前方案直接使用在线服务返回的预览，本地 X-ASR 设置暂不生效。")
        } else if !d.overlay_enabled || !d.partial_enabled {
            hint("开启浮窗和实时显示后，可选择本地预览模型。")
        } else if preview_folder(d) != preview_folder(&self.saved) {
            hint("本地模型目录已变更。应用后检查 X-ASR 是否可用。")
        } else if d.stream_available {
            self.switch(
                "使用 X-ASR 流式预览",
                "每 480 毫秒处理一段语音。关闭后使用 SenseVoice。",
                |s| &mut s.stream_preview,
                cx,
            )
        } else {
            hint("未找到完整的 X-ASR 文件。基础模型可用时使用 SenseVoice 预览。")
        };
        section("显示与实时预览 · 全局").child(display.child(divider()).child(preview.py(px(14.))))
    }

    pub(super) fn dictionary(&mut self, _window: &mut Window, cx: &mut Context<Self>) -> Div {
        let d = &self.draft;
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
            .child(
                path_text(if d.dict_location == "portable" {
                    &d.dict_portable_path
                } else {
                    &d.dict_user_path
                })
                .text_size(px(13.))
                .text_color(rgb(MUTED)),
            )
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
                    "添加、编辑或导入词条会立即保存，取消设置不会撤销。"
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
        section("词库与替换 · 全局").child(dictionary)
    }

    fn clear_records_row(&self, cx: &mut Context<Self>) -> Div {
        row(
            "输入记录",
            "清理当前归档、旧清单、上一段听写缓存和当前运行日志。保留听写统计和分段耗时。",
            self.command("clear_records", "清理输入记录…", cx)
                .text_color(rgb(0xb33922)),
        )
    }

    pub(super) fn debug(&mut self, window: &mut Window, cx: &mut Context<Self>) -> Div {
        let statistics = self.stats_panel(window, cx);
        let timing = panel()
            .child(self.switch(
                "记录分段耗时",
                "仅在本机记录时间、随机编号、模式、结果类别、回退和耗时。不含录音或文字。",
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
            .child(path_row(
                "耗时日志",
                &self.draft.timing_path,
                self.command("open_timing", "打开目录", cx),
            ))
            .child(hint("每份最多 1 MiB，另保留 3 份旧文件。关闭后停止新增，历史保留。退出后可删除 timing.jsonl 及其 .1 到 .3 备份。记录时间可与其他日志关联。").pb(px(14.)));
        let keep = self.field("debug_keep", "100", false, window, cx);
        let d = &self.draft;
        let capture = panel()
            .child(self.switch(
                "保存录音",
                "成功听写后保存 WAV 音频。录音可能包含旁人的声音。",
                |s| &mut s.save_audio,
                cx,
            ))
            .child(divider())
            .child(self.switch(
                "保存识别结果",
                "保存识别原文、处理结果和识别参数（JSON）。两项可单独开启。",
                |s| &mut s.save_transcript,
                cx,
            ))
            .child(divider())
            .child(row(
                "保留上限（条）",
                "10 至 500 条。每次新增记录时删除超出的最早记录，音频和文字按同一次听写计数。",
                div().w(px(92.)).child(keep),
            ))
            .child(divider())
            .child(row(
                "历史归档",
                d.archive_status.clone(),
                self.command("refresh_status", "刷新统计", cx),
            ))
            .child(divider())
            .child(path_row(
                if d.archive_shared {
                    "归档目录 · 当前用户的各版本共用"
                } else {
                    "归档目录 · 随当前配置保存"
                },
                &d.archive_path,
                self.command("open_archive", "打开目录", cx),
            ))
            .child(
                hint("旧版导出的 manifest.jsonl 可能含识别正文，计入占用空间，独立于保留上限。")
                    .pb(px(12.)),
            )
            .child(divider())
            .child(self.clear_records_row(cx));
        let logs = panel()
            .child(path_row(
                "运行日志",
                &d.log_path,
                self.command("open_logs", "打开目录", cx),
            ))
            .child(
                hint("仅记录运行信息和字数。旧日志可能包含听写正文，升级或关闭保存不会删除历史。")
                    .pb(px(14.)),
            );
        div()
            .child(
                section("本机语料 · 所有方案共用")
                    .child(hint("应用后跨重启生效。关闭开关只停止新增，不删除历史。"))
                    .child(capture),
            )
            .child(section("听写统计").child(statistics))
            .child(section("听写性能").child(timing))
            .child(section("运行信息").child(logs))
    }

    pub(super) fn privacy(&mut self, _window: &mut Window, cx: &mut Context<Self>) -> Div {
        let d = &self.draft;
        let storage = panel()
            .child(self.clear_records_row(cx))
            .child(divider())
            .child(path_row(
                "本应用保存的密钥",
                &d.env_path,
                self.command("clear_keys", "清除密钥…", cx)
                    .text_color(rgb(0xb33922)),
            ))
            .child(
                hint("保留环境变量、DSH、旧版通用密钥和其他字段，相关服务仍可能可用。").pb(px(12.)),
            )
            .child(divider())
            .child(path_row(
                "设置与听写方案",
                &d.config_path,
                self.command("reset_settings", "还原默认设置…", cx)
                    .text_color(rgb(0xb33922)),
            ))
            .child(
                hint("还原会移除自建方案与规则，保留词库、密钥文件、历史记录和本地模型。")
                    .pb(px(12.)),
            );
        let privacy = group()
            .child("录音与文字")
            .child(hint("默认本机识别。可在「调试与语料」独立保存录音和识别文字。最近一次听写原文和最近提交的定稿留在内存中，退出时释放。模拟键盘不使用剪贴板。智能长文和整段粘贴可能临时使用剪贴板，排除 Windows 历史和云同步，第三方管理器仍可能读取。失败补救和托盘复制会替换剪贴板并保留定稿，同样排除 Windows 历史和云同步。"))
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
            .child(hint("默认只用环境变量和本机 .env 文件。诊断报告在本机生成，含设备名和路径，分享前请检查。"));
        div()
            .child(section("管理本机数据 · 确认后立即执行").child(storage))
            .child(section("高级 · DSH 只读访问").child(panel()
                .child(path_row("听写模型与 VAD", &self.draft.dsh_model_path,
                    self.command("dsh_models", if self.draft.dsh_models { "撤销模型授权" } else { "授权读取模型…" }, cx)))
                .when(self.draft.dsh_models, |s| s.child(self.command("dsh_folder", "填入默认目录", cx)))
                .child(hint("授权后才可选用 DSH 模型。请只加载可信来源的文件。模型更新或移除会影响识别。").py(px(10.)))
                .child(divider())
                .child(path_row("文字整理凭据", &self.draft.dsh_key_path,
                    self.command("dsh_credentials", if self.draft.dsh_credentials { "撤销凭据授权" } else { "授权读取凭据…" }, cx)))
                .child(hint("仅用于明确选择的 DeepSeek、OpenCode Go 官方接口，调用可能计费。授权和撤销经确认立即生效，不改动原件。").pb(px(14.)))))
            .child(section("隐私说明").child(panel().child(privacy)))
    }
}

fn preview_folder(settings: &Settings) -> &str {
    let p = settings.active();
    if p.kind == "local" && !p.folder.is_empty() {
        &p.folder
    } else {
        &settings.model_dir
    }
}
