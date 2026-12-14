use super::*;

fn section(title: impl Into<SharedString>) -> Div {
    div().flex().flex_col().gap(px(10.)).mb(px(22.)).child(
        div()
            .text_size(px(14.))
            .text_color(rgb(MUTED))
            .font_weight(FontWeight::SEMIBOLD)
            .child(title.into()),
    )
}

fn panel() -> Div {
    div()
        .flex()
        .flex_col()
        .rounded(px(12.))
        .border_1()
        .border_color(rgb(LINE))
        .px(px(18.))
        .bg(rgb(0xfafbfd))
}

fn hint(text: impl Into<SharedString>) -> Div {
    div()
        .text_size(px(13.))
        .line_height(px(20.))
        .text_color(rgb(MUTED))
        .child(text.into())
}

fn row(title: &'static str, detail: impl Into<SharedString>, control: impl IntoElement) -> Div {
    let detail = detail.into();
    div()
        .flex()
        .items_center()
        .gap(px(14.))
        .py(px(14.))
        .child(
            div()
                .flex_1()
                .min_w_0()
                .flex()
                .flex_col()
                .gap(px(3.))
                .child(title)
                .when(!detail.is_empty(), |el| el.child(hint(detail))),
        )
        .child(control)
}

fn divider() -> Div {
    div().h(px(1.)).bg(rgb(LINE))
}

fn warning(text: impl Into<SharedString>) -> Div {
    hint(text)
        .rounded(px(8.))
        .bg(rgb(0xfff4de))
        .text_color(rgb(0x874c0a))
        .py(px(9.))
        .px(px(12.))
}

impl Editor {
    fn switch(
        &self,
        label: &'static str,
        detail: &'static str,
        field: fn(&mut Settings) -> &mut bool,
        cx: &mut Context<Self>,
    ) -> Div {
        let selected = *field(&mut self.draft.clone());
        let button = self
            .button(label, cx, move |s, _| {
                let value = field(&mut s.draft);
                *value = !*value;
                s.notice = None;
            })
            .aria_label(format!("{label}，{}", if selected { "开" } else { "关" }))
            .w(px(42.))
            .h(px(24.))
            .rounded_full()
            .px(px(3.))
            .when(selected, |s| {
                s.bg(rgb(ACCENT))
                    .justify_end()
                    .hover(|s| s.bg(rgb(0x194da8)))
            })
            .when(!selected, |s| {
                s.bg(rgb(0x95a4b8))
                    .justify_start()
                    .hover(|s| s.bg(rgb(0x798ca6)))
            })
            .child(div().size(px(16.)).rounded_full().bg(rgb(WHITE)));
        row(label, detail, button)
    }

    fn choices(
        &self,
        key: &'static str,
        field: fn(&mut Settings) -> &mut String,
        values: &[(&'static str, &'static str)],
        cx: &mut Context<Self>,
    ) -> Div {
        let mut snapshot = self.draft.clone();
        let selected = field(&mut snapshot);
        div()
            .flex()
            .flex_wrap()
            .gap(px(6.))
            .children(values.iter().map(|&(value, label)| {
                let on = selected == value;
                self.button(format!("{key}-{value}"), cx, move |s, _| {
                    *field(&mut s.draft) = value.into();
                    if key == "cleanup" && !s.draft.valid_cleanup() {
                        s.draft.pauses = true;
                    }
                    s.notice = None;
                })
                .px(px(12.))
                .h(px(35.))
                .text_size(px(14.))
                .when(on, |s| {
                    s.bg(rgb(TINT))
                        .border_color(rgb(0x95b6f6))
                        .text_color(rgb(ACCENT))
                        .font_weight(FontWeight::SEMIBOLD)
                })
                .when(!on, |s| {
                    s.bg(rgb(WHITE))
                        .border_color(rgb(LINE))
                        .hover(|s| s.bg(rgb(0xeff4fd)))
                })
                .child(label)
            }))
    }

    pub(super) fn dictate(&self, cx: &mut Context<Self>) -> Div {
        let d = &self.draft;
        let keys = div()
            .flex()
            .flex_wrap()
            .gap(px(6.))
            .children(d.hotkey.split('+').map(|key| {
                let label = key
                    .trim()
                    .replace("windows", "Win")
                    .replace("ctrl", "Ctrl")
                    .replace("left ", "左 ")
                    .replace("right ", "右 ");
                div()
                    .bg(rgb(WHITE))
                    .border_1()
                    .border_color(rgb(LINE))
                    .rounded(px(6.))
                    .px(px(10.))
                    .py(px(4.))
                    .child(label)
            }));
        let explain = match d.mode.as_str() {
            "hold" => "按住热键开始录音，松开结束。",
            "toggle" => "按一下开始录音，再按一下结束。",
            _ => "点一下开始，再点一下结束。按住 0.35 秒以上，松开即可结束。",
        };
        div()
            .child(
                section("录音").child(
                    panel()
                        .child(row("唤醒热键", "可在详细设置中重新录制热键。", keys))
                        .child(divider())
                        .child(
                            div()
                                .py(px(16.))
                                .flex()
                                .flex_col()
                                .gap(px(11.))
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
                                .child(hint(explain)),
                        ),
                ),
            )
            .child(section("听写完成后").child(panel().child(self.switch(
                "自动上屏",
                "关闭后点浮窗确认。无法输入时才复制并提示。",
                |s| &mut s.paste,
                cx,
            ))))
            .child(hint("麦克风、录音时长和按键自检可在详细设置中调整。"))
    }

    pub(super) fn recognize(&self, cx: &mut Context<Self>) -> Div {
        let d = &self.draft;
        let details = match d.backend.as_str() {
            "cuda06" => "千问 0.6B 需要约 2 GiB 显存。未安装 CUDA 组件时使用 CPU。",
            "cuda17" => "千问 1.7B 需要约 4.3 GiB 显存。未安装 CUDA 组件时使用 CPU。",
            "cpu" => "千问 0.6B 使用 CPU 推理。未安装时使用快速模型。",
            _ => "使用 CPU 快速定稿，不使用千问热词。",
        };
        let profile = panel()
            .child(row(
                "当前方案",
                d.profile.clone(),
                self.advanced("engine", "管理方案", cx),
            ))
            .child(divider())
            .child(hint(format!("识别状态　{}", d.status)).py(px(11.)));
        let models = [
            ("fast", "快速 CPU"),
            ("cpu", "0.6B CPU"),
            ("cuda06", "0.6B CUDA"),
            ("cuda17", "1.7B CUDA"),
        ];
        let choices = self.choices("backend", |s| &mut s.backend, &models, cx);
        let preview = self.switch(
            "使用 X-ASR 流式预览",
            "关闭或未安装 X-ASR 时使用 SenseVoice。",
            |s| &mut s.stream_preview,
            cx,
        );
        let remote_note =
            "当前方案会把语音发给识别服务，可能产生费用。本地定稿引擎仅在本地识别时使用。";
        div()
            .child(
                section("听写方案")
                    .child(profile)
                    .when(d.remote, |s| s.child(warning(remote_note))),
            )
            .child(
                section("本地定稿引擎").child(
                    panel()
                        .py(px(16.))
                        .gap(px(10.))
                        .child(choices)
                        .child(hint(details)),
                ),
            )
            .child(section("预览模型").child(panel().child(preview)))
    }

    pub(super) fn cleanup(&self, cx: &mut Context<Self>) -> Div {
        let d = &self.draft;
        let mode = panel()
            .py(px(14.))
            .child(self.choices(
                "cleanup",
                |s| &mut s.cleanup,
                &[("off", "关闭"), ("local", "本机清理"), ("api", "API 清理")],
                cx,
            ))
            .when(d.cleanup == "local", |s| {
                s.child(self.switch(
                    "清理句中停顿",
                    "我觉得，嗯，应该 → 我觉得应该",
                    |s| &mut s.pauses,
                    cx,
                ))
                .child(divider())
                .child(self.switch(
                    "删除明显重复的内容",
                    "能不能，能不能试试 → 能不能试试",
                    |s| &mut s.repeats,
                    cx,
                ))
                .when(!d.valid_cleanup(), |s| {
                    s.child(warning("请至少选一项，或关闭自动整理。"))
                })
            })
            .when(d.cleanup == "api", |s| {
                let notice = match d.provider.as_str() {
                    "" | "auto" | "未选择" => "请先配置服务。启用后会发送听写文字，清理句中停顿和明显重复的内容，可能产生费用。".to_owned(),
                    name => format!("会将听写文字发给「{name}」清理句中停顿和明显重复的内容，可能产生费用。"),
                };
                s.child(warning(notice).mt(px(12.)))
                .child(
                    div()
                        .flex()
                        .justify_end()
                        .mt(px(6.))
                        .child(self.advanced("service", "配置服务", cx).id("api-service")),
                )
            });
        div()
            .child(section(format!("上屏前处理 · {}", d.profile)).child(mode))
            .child(
                section("文字格式").child(
                    panel()
                        .child(self.switch(
                            "去掉整段末尾的句号",
                            "保留问号和感叹号。",
                            |s| &mut s.trim_period,
                            cx,
                        ))
                        .child(divider())
                        .child(self.switch(
                            "转换数字、单位和编号",
                            "例如，将“幺二幺四”转为“1214”。",
                            |s| &mut s.normalize_numbers,
                            cx,
                        ))
                        .child(divider())
                        .child(self.switch(
                            "去掉中文里多余的空格",
                            "",
                            |s| &mut s.normalize_cjk_spaces,
                            cx,
                        )),
                ),
            )
            .child(
                section("手动整理上一段").child(
                    panel()
                        .child(row(
                            "模型服务",
                            d.provider.clone(),
                            self.advanced("service", "配置服务", cx),
                        ))
                        .child(divider())
                        .child(self.switch(
                            "手动整理时允许使用模型服务",
                            "分段、分条和提取要点会发送文字给所选服务，可能产生费用。",
                            |s| &mut s.llm_enabled,
                            cx,
                        ))
                        .child(divider())
                        .child(
                            div()
                                .py(px(14.))
                                .flex()
                                .flex_col()
                                .gap(px(10.))
                                .child("托盘菜单的默认档位")
                                .child(self.choices(
                                    "task",
                                    |s| &mut s.llm_task,
                                    &[
                                        ("none", "不整理"),
                                        ("light", "轻度整理"),
                                        ("format", "只分段"),
                                        ("strict", "严格分条"),
                                        ("points", "提取要点"),
                                    ],
                                    cx,
                                )),
                        ),
                ),
            )
    }

    pub(super) fn overlay(&self, cx: &mut Context<Self>) -> Div {
        let location = if self.draft.dict_location == "user" {
            "当前 Windows 用户"
        } else {
            "随程序携带"
        };
        div()
            .child(
                section("听写胶囊").child(
                    panel()
                        .child(self.switch(
                            "在屏幕底部显示浮窗",
                            "录音和识别时显示当前状态。",
                            |s| &mut s.overlay_enabled,
                            cx,
                        ))
                        .child(divider())
                        .child(self.switch(
                            "实时显示听写内容",
                            "在「识别」中可以切换预览模型。",
                            |s| &mut s.partial_enabled,
                            cx,
                        )),
                ),
            )
            .child(section("个人词库").child(panel().child(row(
                "存储位置",
                location,
                hint("在详细设置中管理词条和位置"),
            ))))
    }
}
