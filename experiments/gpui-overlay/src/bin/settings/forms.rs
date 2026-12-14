use super::*;
use gpui_kit::component::input::{Input, InputContentType, InputEvent, Textarea};

impl Editor {
    pub(super) fn clear_profile_key(&mut self) {
        self.draft.active_mut().forget_key();
        self.inputs.remove("profile_key");
    }
    pub(super) fn clear_service_key(&mut self) {
        self.draft.llm_key.clear();
        self.draft.llm_has_key = false;
        self.inputs.remove("llm_key");
    }

    // Retain text entities to preserve selection, undo and IME composition across renders.
    pub(super) fn field(
        &mut self,
        key: &'static str,
        placeholder: &'static str,
        secret: bool,
        window: &mut Window,
        cx: &mut Context<Self>,
    ) -> Div {
        if !self.inputs.contains_key(key) {
            let value = match self.draft.number(key) {
                Some((n, ..)) => n.to_string(),
                None => self.draft.text(key).clone(),
            };
            let input = cx.new(|cx| {
                InputState::new(window, cx)
                    .masked(secret)
                    .default_value(value)
                    .placeholder(placeholder)
            });
            cx.subscribe(&input, move |s, entity, event: &InputEvent, cx| {
                if !matches!(event, InputEvent::Change) || s.inputs.get(key) != Some(&entity) {
                    return;
                }
                let value = entity.read(cx).value().to_string();
                if let Some((n, ..)) = s.draft.number(key) {
                    if let Ok(parsed) = value.parse() {
                        *n = parsed;
                    }
                } else if *s.draft.text(key) != value {
                    *s.draft.text(key) = value;
                    match key {
                        "profile_url" | "profile_workspace" => s.clear_profile_key(),
                        "profile_name" => s.draft.profile = s.draft.active().name.clone(),
                        "llm_workspace" => s.clear_service_key(),
                        _ => (),
                    }
                }
                s.notice = None;
                cx.notify();
            })
            .detach();
            self.inputs.insert(key, input);
        }
        let input = Input::new(&self.inputs[key]).disabled(self.pending.is_some());
        let input = if secret {
            input.content_type(InputContentType::Password)
        } else {
            input
        };
        div().w_full().min_w_0().child(input)
    }

    pub(super) fn labeled_field(
        &mut self,
        key: &'static str,
        label: &'static str,
        placeholder: &'static str,
        window: &mut Window,
        cx: &mut Context<Self>,
    ) -> Div {
        div()
            .flex()
            .items_center()
            .gap(px(12.))
            .child(
                div()
                    .w(px(114.))
                    .flex_none()
                    .text_size(px(14.))
                    .child(label),
            )
            .child(div().flex_1().min_w_0().child(self.field(
                key,
                placeholder,
                key.ends_with("_key"),
                window,
                cx,
            )))
    }

    fn instructions(&mut self, window: &mut Window, cx: &mut Context<Self>) -> Div {
        let prompt = self.prompt.get_or_insert_with(|| {
            let input = cx.new(|cx| {
                TextareaState::new(window, cx)
                    .rows(3)
                    .default_value(self.draft.llm_prompt_custom.clone())
                    .placeholder("例如，按负责人归纳待办事项")
            });
            cx.subscribe(&input, |s, entity, event: &InputEvent, cx| {
                if matches!(event, InputEvent::Change) && s.prompt.as_ref() == Some(&entity) {
                    s.draft.llm_prompt_custom = entity.read(cx).value().to_string();
                    s.preview.clear();
                    s.notice = None;
                    cx.notify();
                }
            })
            .detach();
            input
        });
        div()
            .w_full()
            .child(Textarea::new(prompt).disabled(self.pending.is_some()))
    }

    pub(super) fn service(&mut self, window: &mut Window, cx: &mut Context<Self>) -> Div {
        let provider = self.draft.provider.clone();
        let mut form = panel().py(px(16.)).gap(px(13.)).child(self.choices(
            "provider",
            |s| &mut s.provider,
            &[
                ("local", "本机"),
                ("qwen", "千问"),
                ("deepseek", "DeepSeek"),
                ("opencode-go", "OpenCode Go"),
                ("auto", "自动"),
            ],
            cx,
        ));
        match provider.as_str() {
            "qwen" => {
                form = form
                    .child(self.labeled_field(
                        "llm_qwen_model",
                        "整理模型",
                        "qwen3.7-flash",
                        window,
                        cx,
                    ))
                    .child(self.choices("llm_region", |s| &mut s.llm_region, REGIONS, cx))
                    .child(self.labeled_field(
                        "llm_workspace",
                        "业务空间 ID",
                        "百炼业务空间 ID",
                        window,
                        cx,
                    ));
            }
            "local" => {
                form = form
                    .child(self.labeled_field(
                        "llm_local_model",
                        "本机模型",
                        "填写本机模型 ID",
                        window,
                        cx,
                    ))
                    .child(self.labeled_field(
                        "llm_local_url",
                        "本机接口",
                        "http://127.0.0.1:1234/v1",
                        window,
                        cx,
                    ))
                    .child(hint("仅连接本机。请先启动兼容服务并加载模型。"));
            }
            _ => {
                form = form.child(self.labeled_field(
                    "llm_model",
                    "整理模型",
                    "留空使用默认模型",
                    window,
                    cx,
                ))
            }
        }
        if matches!(provider.as_str(), "qwen" | "deepseek" | "opencode-go") {
            let placeholder = if self.draft.llm_has_key {
                "已配置，留空沿用"
            } else {
                "输入服务密钥"
            };
            form = form
                .child(self.labeled_field("llm_key", "API Key", placeholder, window, cx))
                .child(hint(
                    "密钥保存在本机 .env 文件中。更换服务或业务空间后需重新确认密钥。",
                ));
        } else if provider == "auto" {
            form = form.child(hint(
                "手动整理时自动匹配已有服务。使用上屏前 API 清理时需明确选择服务。",
            ));
        }
        form = form
            .child(divider())
            .child(
                div()
                    .flex()
                    .items_center()
                    .gap(px(12.))
                    .child(div().w(px(114.)).text_size(px(14.)).child("超时（秒）"))
                    .child(div().w(px(86.)).child(self.field(
                        "llm_timeout",
                        "8",
                        false,
                        window,
                        cx,
                    )))
                    .child(hint("3 至 30 秒"))
                    .child(div().flex_1())
                    .child(self.command("check_service", "检查模型配置", cx)),
            )
            .child(hint("检查只核对本机配置，不会向服务发送请求。"));
        let prompt = panel()
            .py(px(16.))
            .gap(px(10.))
            .child("提取要点的附加要求（可选）")
            .child(self.instructions(window, cx))
            .child(divider())
            .child(
                div()
                    .flex()
                    .items_center()
                    .justify_between()
                    .child(self.link("cleanup", "选择手动整理档位", cx))
                    .child(self.command("preview_prompt", "刷新档位说明", cx)),
            )
            .when(!self.preview.is_empty(), |s| {
                s.child(hint(self.preview.clone()))
            });
        div()
            .child(section("上屏前清理与手动整理共用的服务").child(form))
            .child(section("手动整理").child(prompt))
    }
}
