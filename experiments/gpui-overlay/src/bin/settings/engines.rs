use super::*;

impl Editor {
    fn select_profile(&mut self, id: &str) {
        self.draft.select(id);
        self.inputs.retain(|key, _| !key.starts_with("profile_"));
        self.notice = None;
        self.deleting = false;
    }

    fn add_profile(&mut self) {
        let id = format!(
            "new-{}",
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap_or_default()
                .as_nanos()
        );
        let mut number = 1;
        let name = loop {
            let name = format!("新方案 {number}");
            if !self.draft.asr_profiles.iter().any(|p| p.name == name) {
                break name;
            }
            number += 1;
        };
        self.draft.asr_profiles.push(Profile {
            id: id.clone(),
            name,
            kind: "qwen".into(),
            region: "北京".into(),
            url: "http://127.0.0.1:8000/v1".into(),
            cleanup: "off".into(),
            pauses: true,
            fallback: true,
            ..Default::default()
        });
        self.select_profile(&id);
    }

    fn profile_picker(&self, cx: &mut Context<Self>) -> Div {
        let mut profiles = div().flex().flex_wrap().gap(px(7.));
        for p in &self.draft.asr_profiles {
            let id = p.id.clone();
            let active = p.id == self.draft.asr_active;
            profiles = profiles.child(
                self.button(format!("profile-{id}"), cx, move |s, _| {
                    s.select_profile(&id)
                })
                .px(px(12.))
                .h(px(36.))
                .gap(px(8.))
                .border_color(rgb(LINE))
                .when(active, |s| {
                    s.bg(rgb(TINT))
                        .text_color(rgb(ACCENT))
                        .border_color(rgb(0x95b6f6))
                        .child(icon("\u{e73e}").text_size(px(12.)))
                })
                .when(!active, |s| s.bg(rgb(WHITE)).hover(|s| s.bg(rgb(TINT))))
                .child(
                    div()
                        .max_w(px(218.))
                        .truncate()
                        .child(if p.name.is_empty() {
                            "未命名".to_owned()
                        } else {
                            p.name.clone()
                        }),
                ),
            );
        }
        profiles.child(
            self.button("add-profile", cx, |s, _| s.add_profile())
                .h(px(36.))
                .px(px(12.))
                .border_color(rgb(LINE))
                .text_color(rgb(ACCENT))
                .hover(|s| s.bg(rgb(TINT)))
                .child("＋ 新建方案"),
        )
    }

    fn deletion(&self, cx: &mut Context<Self>) -> Div {
        let mut bar = div().flex().items_center().gap(px(8.)).justify_end();
        if self.deleting {
            bar = bar
                .child(hint("应用后将删除此方案及其本地密钥。").flex_1())
                .child(
                    self.button("keep-profile", cx, |s, _| s.deleting = false)
                        .px(px(10.))
                        .h(px(33.))
                        .border_color(rgb(LINE))
                        .child("保留"),
                );
        }
        bar.child(
            self.button("delete-profile", cx, |s, _| {
                if s.deleting {
                    let id = s.draft.asr_active.clone();
                    s.select_profile("local");
                    s.draft.asr_profiles.retain(|p| p.id != id);
                } else {
                    s.deleting = true;
                }
            })
            .h(px(33.))
            .px(px(10.))
            .text_color(rgb(0xb33922))
            .hover(|s| s.bg(rgb(0xffede9)))
            .child(if self.deleting {
                "确认删除"
            } else {
                "删除方案"
            }),
        )
    }

    pub(super) fn engine(&mut self, window: &mut Window, cx: &mut Context<Self>) -> Div {
        let kind = self.draft.active().kind.clone();
        let selected = section("选择方案 · 应用或保存后生效").child(self.profile_picker(cx));
        if self.draft.asr_active == "local" {
            return div()
                .child(selected)
                .child(
                    section("本地默认").child(
                        panel()
                            .child(row(
                                "本地模型",
                                "录音保留在本机。识别语言和模型目录可在识别页设置。",
                                self.link("asr", "本地识别设置", cx),
                            ))
                            .child(divider())
                            .child(row(
                                "上屏前处理",
                                "每套方案可单独选择清理方式。",
                                self.link("cleanup", "文字整理", cx),
                            )),
                    ),
                )
                .child(hint("使用千问 3.1 Flash 或其他在线服务时，请先新建方案。"));
        }
        let mut form = panel()
            .py(px(15.))
            .gap(px(12.))
            .child(self.labeled_field("profile_name", "方案名称", "输入方案名称", window, cx))
            .child(self.choices(
                "kind",
                |s| &mut s.active_mut().kind,
                &[
                    ("qwen", "千问 3.1 Flash"),
                    ("openai", "OpenAI 兼容转写"),
                    ("local", "本地模型"),
                ],
                cx,
            ));
        if kind == "local" {
            form = form
                .child(
                    div()
                        .flex()
                        .items_center()
                        .gap(px(8.))
                        .child(div().flex_1().min_w_0().child(self.field(
                            "profile_folder",
                            "本地模型目录",
                            false,
                            window,
                            cx,
                        )))
                        .child(self.command("browse_profile", "浏览…", cx)),
                )
                .child(hint("此方案使用指定目录，其他参数沿用识别页的设置。"));
        } else {
            if kind == "qwen" {
                form = form
                    .child(hint(
                        "松开热键后一次性上传整段录音，最长 5 分钟。模型自带润色。",
                    ))
                    .child(self.choices("region", |s| &mut s.active_mut().region, REGIONS, cx))
                    .child(self.labeled_field(
                        "profile_workspace",
                        "业务空间 ID",
                        "百炼业务空间 ID",
                        window,
                        cx,
                    ));
            } else {
                form = form
                    .child(self.labeled_field(
                        "profile_url",
                        "服务地址",
                        "https://example.com/v1",
                        window,
                        cx,
                    ))
                    .child(self.labeled_field(
                        "profile_model",
                        "模型 ID",
                        "转写模型名称",
                        window,
                        cx,
                    ))
                    .child(hint("HTTP 连接未经加密，仅用于可信本机或内网。"));
            }
            let note = if self.draft.active().has_key {
                "已配置，留空沿用"
            } else if kind == "qwen" {
                "填写该业务空间的 API Key"
            } else {
                "支持免密的服务可留空"
            };
            form = form
                .child(self.labeled_field("profile_key", "API Key", note, window, cx))
                .child(hint(
                    "密钥保存在本机 .env 文件中。更换服务地址或业务空间后需重新填写。",
                ))
                .child(divider())
                .child(
                    div()
                        .flex()
                        .gap(px(12.))
                        .items_center()
                        .child(self.command("test_asr", "测试连接", cx))
                        .child(
                            hint("确认后发送 1 秒合成静音，不读取麦克风，可能产生费用。").flex_1(),
                        ),
                )
                .when(kind == "qwen", |el| {
                    el.child(self.switch(
                        "保留方言表达",
                        "关闭时将方言转为普通话。",
                        |s| &mut s.active_mut().keep_dialect,
                        cx,
                    ))
                })
                .child(self.switch(
                    "服务失败后用本地模型重试",
                    "关闭后只提示错误。",
                    |s| &mut s.active_mut().fallback,
                    cx,
                ));
        }
        div().child(selected).child(
            section(self.draft.active().label()).child(form).child(
                div()
                    .flex()
                    .justify_between()
                    .items_center()
                    .child(self.link("cleanup", "文字整理", cx))
                    .child(self.deletion(cx)),
            ),
        )
    }
}
