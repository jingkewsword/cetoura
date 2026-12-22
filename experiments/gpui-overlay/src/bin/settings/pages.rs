use super::*;

pub(super) const TASKS: &[(&str, &str)] = &[
    ("none", "不整理"),
    ("light", "轻度整理"),
    ("format", "只分段"),
    ("strict", "严格分条"),
    ("points", "提取要点"),
];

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
    title: impl Into<SharedString>,
    detail: impl Into<SharedString>,
    control: impl IntoElement,
) -> Div {
    let detail = detail.into();
    let title: SharedString=title.into();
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

// A path can contain many directories. Keep it in a single layout node and
// give the line breaker a soft break after each separator. Only the display
// string contains U+200B. The original path stays in the settings snapshot.
pub(super) fn path_text(path: &str) -> Div {
    div().min_w_0().child(path.replace('\\', "\\\u{200b}"))
}

pub(super) fn path_row(title: &'static str, path: &str, control: impl IntoElement) -> Div {
    div()
        .flex()
        .items_center()
        .gap(px(14.))
        .py(px(14.))
        .child(
            div().flex_1().min_w_0().child(title).child(
                path_text(path)
                    .mt(px(3.))
                    .text_size(px(13.))
                    .line_height(px(20.))
                    .text_color(rgb(MUTED)),
            ),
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
                s.preview.clear();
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
                let on =
                    selected == value || (key == "tier" && value == "preview" && selected == "api");
                let legacy = key == "tier" && value == "raw" && selected == "off";
                self.button(format!("{key}-{value}"), cx, move |s, _| {
                    if on {
                        return;
                    }
                    if key == "provider" {
                        s.draft.select_provider(value);
                        s.inputs.remove("llm_key");
                        s.inputs.remove("llm_model");
                    } else {
                        *field(&mut s.draft) = value.into();
                    }
                    match key {
                        "region" => {
                            s.clear_profile_key();
                            s.inputs.remove("profile_workspace");
                        }
                        "llm_region" => {
                            s.clear_service_key();
                            s.inputs.remove("llm_workspace");
                        }
                        "tier" => {
                            if value == "local" && !s.draft.valid_cleanup() {
                                s.draft.pauses = true;
                            }
                        }
                        "smart-task" if value == "points" => s.draft.cleanup = "preview".into(),
                        _ => (),
                    }
                    s.preview.clear();
                    s.notice = None;
                })
                .px(px(12.))
                .h(px(35.))
                .text_size(px(14.))
                .when(on || legacy, |s| {
                    s.bg(rgb(TINT))
                        .border_color(rgb(0x95b6f6))
                        .text_color(rgb(ACCENT))
                        .font_weight(FontWeight::SEMIBOLD)
                })
                .when(!on && !legacy, |s| {
                    s.bg(rgb(WHITE))
                        .border_color(rgb(LINE))
                        .hover(|s| s.bg(rgb(0xeff4fd)))
                })
                .child(if legacy { "原文 · 兼容" } else { label })
            }))
    }
}
