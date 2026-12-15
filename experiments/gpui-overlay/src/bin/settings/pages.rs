use super::*;

pub(super) fn section(title: impl Into<SharedString>) -> Div {
    div().flex().flex_col().gap(px(10.)).mb(px(22.)).child(
        div()
            .text_size(px(14.))
            .text_color(rgb(MUTED))
            .font_weight(FontWeight::SEMIBOLD)
            .child(title.into()),
    )
}

pub(super) fn panel() -> Div {
    div()
        .flex()
        .flex_col()
        .rounded(px(12.))
        .border_1()
        .border_color(rgb(LINE))
        .px(px(18.))
        .bg(rgb(0xfafbfd))
}

pub(super) fn hint(text: impl Into<SharedString>) -> Div {
    div()
        .text_size(px(13.))
        .line_height(px(20.))
        .text_color(rgb(MUTED))
        .child(text.into())
}

pub(super) fn row(
    title: &'static str,
    detail: impl Into<SharedString>,
    control: impl IntoElement,
) -> Div {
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

pub(super) fn divider() -> Div {
    div().h(px(1.)).bg(rgb(LINE))
}

pub(super) fn warning(text: impl Into<SharedString>) -> Div {
    hint(text)
        .rounded(px(8.))
        .bg(rgb(0xfff4de))
        .text_color(rgb(0x874c0a))
        .py(px(9.))
        .px(px(12.))
}

impl Editor {
    pub(super) fn switch(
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

    pub(super) fn choices(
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
                    if field(&mut s.draft) == value {
                        return;
                    }
                    *field(&mut s.draft) = value.into();
                    match key {
                        "region" => {
                            s.clear_profile_key();
                            s.inputs.remove("profile_workspace");
                        }
                        "llm_region" => {
                            s.clear_service_key();
                            s.inputs.remove("llm_workspace");
                        }
                        "provider" => s.clear_service_key(),
                        "task" => s.preview.clear(),
                        _ => (),
                    }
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
                        .child(self.link("service", "配置服务", cx).id("api-service")),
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
                            self.link("service", "配置服务", cx),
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
}
