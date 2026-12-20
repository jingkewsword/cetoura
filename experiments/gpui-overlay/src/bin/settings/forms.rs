use super::*;
use gpui_kit::component::input::{Input, InputContentType, InputEvent, Textarea};

#[derive(Debug, PartialEq, Eq)]
enum WorkspaceMode {
    Required,
    Optional { expanded: bool },
}

fn workspace_mode(region: &str, workspace: &str) -> WorkspaceMode {
    if region == "北京" {
        WorkspaceMode::Optional {
            expanded: !workspace.trim().is_empty(),
        }
    } else {
        WorkspaceMode::Required
    }
}

impl Editor {
    pub(super) fn clear_profile_key(&mut self) {
        self.draft.active_mut().forget_key();
        self.inputs.remove("profile_key");
    }
    pub(super) fn clear_service_key(&mut self) {
        self.draft.llm_key.clear();
        self.draft.llm_has_key = false;
        self.draft.configured_services.retain(|name| name != "qwen");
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
        self.focus_row().w_full().min_w_0().child(input)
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

    pub(super) fn workspace_field(
        &mut self,
        key: &'static str,
        window: &mut Window,
        cx: &mut Context<Self>,
    ) -> Div {
        let (region, workspace, id) = if key == "profile_workspace" {
            let p = self.draft.active();
            (&p.region, &p.workspace, p.id.as_str())
        } else {
            (&self.draft.llm_region, &self.draft.llm_workspace, "llm")
        };
        let WorkspaceMode::Optional { expanded } = workspace_mode(region, workspace) else {
            return self.labeled_field(
                key,
                "业务空间 ID",
                "必填，填写所选地域的业务空间 ID",
                window,
                cx,
            );
        };
        let state =
            window.use_keyed_state(SharedString::from(format!("{key}-{id}")), cx, |_, _| {
                expanded
            });
        let show = *state.read(cx);
        let toggle = self
            .button(format!("{key}-toggle"), cx, move |_, cx| {
                state.update(cx, |open, _| *open = !*open);
            })
            .gap(px(6.))
            .text_size(px(13.))
            .text_color(rgb(ACCENT))
            .child(icon(if show { "\u{e70d}" } else { "\u{e76c}" }).text_size(px(11.)))
            .child("业务空间 ID（可选）");
        let summary = if !show && !workspace.trim().is_empty() {
            hint(workspace.clone())
        } else {
            hint("北京可留空。遇到权限问题时可填写业务空间 ID。")
        };
        div()
            .flex()
            .flex_col()
            .gap(px(7.))
            .child(
                div()
                    .flex()
                    .items_center()
                    .gap(px(8.))
                    .child(toggle)
                    .child(summary.flex_1().min_w_0()),
            )
            .when(show, |el| {
                el.child(self.field(key, "百炼业务空间 ID", false, window, cx))
            })
    }

    pub(super) fn instructions(
        &mut self,
        smart: bool,
        window: &mut Window,
        cx: &mut Context<Self>,
    ) -> Div {
        let container = self.focus_row();
        let value = if smart {
            &self.draft.smart.custom
        } else {
            &self.draft.llm_prompt_custom
        };
        let state = if smart {
            &mut self.smart_prompt
        } else {
            &mut self.prompt
        };
        let prompt = state.get_or_insert_with(|| {
            let input = cx.new(|cx| {
                TextareaState::new(window, cx)
                    .rows(3)
                    .default_value(value.clone())
                    .placeholder("例如，保留技术术语的英文写法")
            });
            cx.subscribe(&input, move |s, entity, event: &InputEvent, cx| {
                let current = if smart { &s.smart_prompt } else { &s.prompt };
                if matches!(event, InputEvent::Change) && current.as_ref() == Some(&entity) {
                    let text = entity.read(cx).value().to_string();
                    if smart {
                        s.draft.smart.custom = text;
                    } else {
                        s.draft.llm_prompt_custom = text;
                    }
                    s.preview.clear();
                    s.notice = None;
                    cx.notify();
                }
            })
            .detach();
            input
        });
        container
            .w_full()
            .child(Textarea::new(prompt).disabled(self.pending.is_some()))
    }

    pub(super) fn service(&mut self, window: &mut Window, cx: &mut Context<Self>) -> Div {
        let d = &self.draft;
        let (label, model) = match d.provider.as_str() {
            "local" => ("本机", &d.llm_local_model),
            "qwen" => ("千问", &d.llm_qwen_model),
            "deepseek" => ("DeepSeek", &d.llm_model),
            "opencode-go" => ("OpenCode Go", &d.llm_model),
            "auto" => ("自动选择", &d.llm_model),
            _ => ("原服务不可用", &d.llm_model),
        };
        let model = match (model.trim(), d.provider.as_str()) {
            ("", "local") => "未填写模型",
            ("", _) => "默认模型",
            (name, _) => name,
        };
        let credential = match d.provider.as_str() {
            "local" => "仅连接本机",
            "auto" => "仅供托盘手动任务",
            "unavailable" => "请重新选择",
            _ if !d.llm_key.is_empty() => "密钥待应用",
            _ if d.llm_has_key => "已配置密钥",
            _ => "请检查密钥",
        };
        let summary = format!("{label} · {model} · {credential} · {} 秒", d.llm_timeout);
        let open = window.use_keyed_state(
            SharedString::from(format!("service-open-{}", d.asr_active)),
            cx,
            |_, _| false,
        );
        let expanded = *open.read(cx);
        let toggle = self
            .button("toggle-service", cx, move |_, cx| {
                open.update(cx, |state, _| *state = !*state);
            })
            .text_color(rgb(ACCENT))
            .h(px(34.))
            .px(px(10.))
            .hover(|s| s.bg(rgb(TINT)))
            .child(if expanded {
                "收起配置"
            } else {
                "配置服务"
            });
        let section = section(format!("文字整理 · {}", d.profile));
        let header = panel().child(row("服务与 API", summary, toggle));
        if !expanded {
            return section.child(header);
        }
        let provider = self.draft.provider.clone();
        let mut form = header
            .pb(px(16.))
            .gap(px(13.))
            .child(divider())
            .child(hint(
                "各方案单独选择服务和模型。同一服务共用地址和密钥，超时对全部方案生效。",
            ))
            .child(self.choices(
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
                    .child(self.workspace_field("llm_workspace", window, cx));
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
                    "密钥在应用后保存到本机 .env，同名环境变量优先。切换方案或服务会保留待应用的密钥，更改千问地域或业务空间后需重新填写。",
                ));
        } else if provider == "auto" {
            form = form.child(hint(
                "仅供托盘的其他手动任务自动匹配已有服务。智能整理需明确选择服务。",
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
                    .child(hint("3 至 30 秒")),
            )
            .child(
                div()
                    .flex()
                    .items_center()
                    .gap(px(12.))
                    .child(self.command("check_service", "检查模型配置", cx))
                    .child(self.command("test_service", "测试连接", cx)),
            )
            .child(hint(
                "检查配置只在本机进行。测试连接会在你确认后发送固定短句，可能计费。",
            ));
        section.child(form)
    }

    pub(super) fn manual_prompt(&mut self, window: &mut Window, cx: &mut Context<Self>) -> Div {
        panel()
            .py(px(16.))
            .gap(px(10.))
            .child("提取要点的附加要求（所有方案共用，可选）")
            .child(self.instructions(false, window, cx))
            .child(self.command("preview_prompt", "查看档位说明", cx))
            .when(
                self.preview_action == "preview_prompt" && !self.preview.is_empty(),
                |s| s.child(hint(self.preview.clone())),
            )
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_empty_beijing_workspaces_start_collapsed() {
        for workspace in ["", "  ", "ws-example"] {
            assert_eq!(
                workspace_mode("北京", workspace),
                WorkspaceMode::Optional {
                    expanded: workspace == "ws-example"
                }
            );
            assert_eq!(workspace_mode("新加坡", workspace), WorkspaceMode::Required);
        }
    }
}
