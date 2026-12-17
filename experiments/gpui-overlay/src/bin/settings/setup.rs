//! The wizard edits a working copy. Its Cancel button restores even unparsed
//! input text, selection and undo history from the ordinary editor.
use super::*;

pub(super) struct Quick {
    pub before: Settings,
    pub first: bool,
    pub step: u8,
    pub status: String,
    pub result: String,
    merge: bool,
    inputs: HashMap<&'static str, Entity<InputState>>,
    smart_prompt: Option<Entity<TextareaState>>,
    preview: String,
}

impl Editor {
    pub(super) fn start_quick(&mut self, first: bool, cx: &mut Context<Self>) {
        if self.quick.is_some() {
            return;
        }
        let merge = self.draft != self.saved
            || self.inputs.iter().any(|(&key, input)| {
                self.draft
                    .number(key)
                    .is_some_and(|(n, ..)| input.read(cx).value().parse::<i32>().ok() != Some(*n))
            });
        let _ = tools::send("quick_open", serde_json::json!({}));
        self.quick = Some(Quick {
            status: String::new(),
            result: String::new(),
            before: self.draft.clone(),
            first,
            step: 1,
            merge,
            inputs: std::mem::take(&mut self.inputs),
            smart_prompt: self.smart_prompt.take(),
            preview: std::mem::take(&mut self.preview),
        });
        if first {
            self.draft.recommend_natural();
        }
        self.open_tool("quick");
    }

    pub(super) fn cancel_quick(&mut self, cx: &mut Context<Self>) {
        // GPUI can schedule one last render after quit (notably on Esc).
        // Keep the page and its state together until the window is gone.
        if self.quick.as_ref().is_some_and(|q| q.first) {
            cx.quit();
            return;
        }
        let Some(quick) = self.quick.take() else {
            return;
        };
        let _ = tools::send("quick_close", serde_json::json!({}));
        self.draft = quick.before;
        self.inputs = quick.inputs;
        self.smart_prompt = quick.smart_prompt;
        self.preview = quick.preview;
        self.open_tool("about");
    }

    pub(super) fn stop_trial(&mut self) {
        let _ = tools::send("cancel_trial", serde_json::json!({}));
        self.notice = Some(("正在取消试说…".into(), false));
    }

    pub(super) fn quick_step(&mut self, step: u8) {
        if let Some(state) = &mut self.quick {
            state.result.clear();
            state.step = step;
            self.notice = None;
            self.refocus = true;
            self.tool_scroll = ScrollHandle::new();
        }
    }

    fn finish_quick(&mut self, cx: &mut Context<Self>) {
        if !self.quick.as_ref().is_some_and(|q| q.merge) {
            // Same validation, on-disk credentials and model reload as Apply.
            self.request("apply", cx);
            return;
        }
        // A wizard opened from a dirty settings window must not silently
        // commit unrelated edits (especially pending service keys).
        let _ = tools::send("quick_close", serde_json::json!({}));
        let mut quick = self.quick.take().unwrap();
        quick.inputs.retain(|key, _| {
            matches!(
                *key,
                "hotkey" | "max_seconds" | "num_threads" | "debug_keep" | "llm_timeout"
            )
        });
        self.inputs = quick.inputs;
        self.smart_prompt = None;
        self.preview.clear();
        self.go("engine");
        self.notice = Some(("已更新草稿。请核对其他更改，再点「应用」。".into(), false));
    }

    pub(super) fn quick_header(&self, window: &Window) -> Div {
        let state = self.quick.as_ref().unwrap();
        let step = match state.step {
            1 => "1 / 3    识别服务",
            2 => "2 / 3    文字整理",
            _ => "3 / 3    试说与完成",
        };
        div()
            .flex_none()
            .flex()
            .items_center()
            .gap(px(13.))
            .px(px(26.))
            .pb(px(16.))
            .border_b_1()
            .border_color(rgb(LINE))
            .child(about::logo(34., window))
            .child(
                div()
                    .font_weight(FontWeight::BOLD)
                    .text_size(px(22.))
                    .child("快速设置"),
            )
            .child(div().flex_1())
            .child(
                hint(step)
                    .text_color(rgb(ACCENT))
                    .bg(rgb(TINT))
                    .rounded_full()
                    .px(px(13.))
                    .py(px(5.)),
            )
    }

    pub(super) fn quick_footer(&self, cx: &mut Context<Self>) -> Div {
        let state = self.quick.as_ref().unwrap();
        if self.pending == Some("download_models") || self.probe.is_some() {
            return self.footer(cx);
        }
        if self.pending == Some("try_voice") {
            return div()
                .flex()
                .items_center()
                .gap(px(12.))
                .px(px(26.))
                .py(px(15.))
                .border_t_1()
                .border_color(rgb(LINE))
                .child(
                    hint(
                        self.notice
                            .clone()
                            .map(|n| n.0)
                            .unwrap_or_else(|| "正在准备试说…".into()),
                    )
                    .flex_1(),
                )
                .child(
                    div()
                        .id("stop-trial")
                        .cursor_pointer()
                        .text_color(rgb(ACCENT))
                        .on_click(cx.listener(|s, _, _, cx| {
                            s.stop_trial();
                            cx.notify();
                        }))
                        .child("取消试说"),
                );
        }
        let step = state.step;
        let finish = step == 3;
        let (message, error) = self.notice.clone().unwrap_or_else(|| {
            let hint = if self.pending.is_some() {
                "正在检查，请稍候…"
            } else if state.merge {
                "已有未应用的更改，完成后将返回草稿。"
            } else if finish {
                "以后可在「设置 → 关于」重新打开快速设置。"
            } else if state.first {
                "跳过后可在「设置 → 关于」重新打开。"
            } else {
                "取消将保留进入前的设置。"
            };
            (hint.to_owned(), false)
        });
        let next = if !finish {
            "下一步"
        } else if state.merge {
            "合并到草稿"
        } else {
            "完成并应用"
        };
        div()
            .flex_none()
            .flex()
            .items_center()
            .gap(px(10.))
            .border_t_1()
            .border_color(rgb(LINE))
            .py(px(15.))
            .px(px(26.))
            .child(
                hint(message)
                    .flex_1()
                    .min_w_0()
                    .when(error, |s| s.text_color(rgb(0xb33922))),
            )
            .child(
                self.button("quick-cancel", cx, |s, cx| s.cancel_quick(cx))
                    .h(px(36.))
                    .px(px(14.))
                    .hover(|s| s.bg(rgb(TINT)))
                    .child(if state.first { "跳过" } else { "取消" }),
            )
            .when(step > 1, |bar| {
                bar.child(
                    self.button("quick-back", cx, move |s, _| s.quick_step(step - 1))
                        .h(px(36.))
                        .px(px(14.))
                        .border_color(rgb(LINE))
                        .hover(|s| s.bg(rgb(TINT)))
                        .child("上一步"),
                )
            })
            .child(
                self.button("quick-next", cx, move |s, cx| {
                    if finish {
                        s.finish_quick(cx);
                    } else if step == 2 {
                        if s.draft.smart_mode() && s.draft.provider == "auto" {
                            s.notice = Some(("请先展开「配置服务」并指定整理服务。".into(), true));
                        } else {
                            s.quick_step(3);
                        }
                    } else {
                        match s.quick_next() {
                            Ok(()) => s.request("quick_check", cx),
                            Err(message) => s.notice = Some((message, true)),
                        }
                    }
                })
                .h(px(36.))
                .px(px(18.))
                .bg(rgb(ACCENT))
                .text_color(rgb(WHITE))
                .hover(|s| s.bg(rgb(0x194da8)))
                .child(next),
            )
    }
}
