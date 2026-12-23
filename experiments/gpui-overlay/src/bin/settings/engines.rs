use super::*;
use gpui_kit::component::{
    Disableable,
    button::Button,
    menu::{DropdownMenu, PopupMenuItem},
};
use protocol::ASR_ENGINES;

pub(super) const STREAMING_NOTICE: &str =
    "开始录音就会联网，边录边上传音频，可能产生费用。取消录音无法撤回已上传的音频。";

impl Editor {
    pub(super) fn profile_dropdown(&self, cx: &mut Context<Self>) -> Div {
        let editor = cx.weak_entity();
        let rows: Vec<_> = self
            .draft
            .asr_profiles
            .iter()
            .map(|p| (p.id.clone(), p.name.clone(), p.id == self.draft.asr_active))
            .collect();
        let button = Button::new("current-profile")
            .label(self.draft.active().name.clone())
            .dropdown_caret(true)
            .outline()
            .disabled(self.pending.is_some())
            .dropdown_menu(move |menu, _, _| {
                let mut menu = menu.min_w(px(230.));
                for (id, name, active) in rows.clone() {
                    let editor = editor.clone();
                    menu = menu.item(PopupMenuItem::new(name).checked(active).on_click(
                        move |_, _, cx| {
                            let _ = editor.update(cx, |s, cx| {
                                if s.pending.is_none() {
                                    s.select_profile(&id);
                                    cx.notify();
                                }
                            });
                        },
                    ));
                }
                menu
            });
        div().min_w_0().max_w(px(270.)).child(button)
    }

    pub(super) fn select_profile(&mut self, id: &str) {
        self.stop_probe();
        if self.tools.page.is_none() {
            let scroll = &self.settings_scroll;
            let anchor = chapter(visible_anchor(scroll));
            self.restore_anchor =
                ANCHORS
                    .iter()
                    .position(|entry| entry.0 == anchor)
                    .and_then(|i| {
                        scroll
                            .bounds_for_item(i)
                            .map(|b| (i, b.top() + scroll.offset().y))
                    });
        }
        self.draft.select(id);
        self.smart_prompt = None;
        self.preview.clear();
        self.inputs.retain(|key, _| {
            !key.starts_with("profile_")
                && !matches!(
                    *key,
                    "qwen_hotwords"
                        | "llm_model"
                        | "llm_local_model"
                        | "llm_qwen_model"
                        | "llm_key"
                )
        });
        self.notice = None;
        self.deleting = false;
    }

    pub(super) fn add_profile(&mut self, copy: bool) {
        let id = format!(
            "new-{}",
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap_or_default()
                .as_nanos()
        );
        let base = if copy {
            format!("{} 副本", self.draft.active().name)
        } else {
            "新方案".into()
        };
        let mut number = 1;
        let name = loop {
            let name = format!("{base} {number}");
            if !self.draft.asr_profiles.iter().any(|p| p.name == name) {
                break name;
            }
            number += 1;
        };
        if copy {
            let typed_key = !self.draft.active().key.is_empty();
            self.draft.copy_active(id.clone(), name);
            self.select_profile(&id);
            if typed_key {
                self.notice = Some((
                    "未复制尚未应用的听写密钥。请核对副本的 API Key。".into(),
                    false,
                ));
            }
            return;
        }
        self.draft.asr_profiles.push(Profile {
            id: id.clone(),
            name,
            kind: "local".into(),
            provider: "local".into(),
            llm_qwen_model: "qwen3.7-flash".into(),
            region: "北京".into(),
            url: "http://127.0.0.1:8000/v1".into(),
            cleanup: "raw".into(),
            pauses: true,
            context: true,
            repeats: true,
            normalize_cjk_spaces: true,
            normalize_numbers: true,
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
        profiles
            .child(
                self.button("add-profile", cx, |s, _| s.add_profile(false))
                    .h(px(36.))
                    .px(px(12.))
                    .border_color(rgb(LINE))
                    .text_color(rgb(ACCENT))
                    .hover(|s| s.bg(rgb(TINT)))
                    .child("＋ 新建方案"),
            )
            .child(
                self.button("copy-profile", cx, |s, _| s.add_profile(true))
                    .h(px(36.))
                    .px(px(12.))
                    .border_color(rgb(LINE))
                    .text_color(rgb(ACCENT))
                    .hover(|s| s.bg(rgb(TINT)))
                    .child("复制当前方案"),
            )
    }

    fn deletion(&self, cx: &mut Context<Self>) -> Div {
        let mut bar = div().flex().items_center().gap(px(8.)).justify_end();
        if self.deleting {
            bar = bar
                .child(hint("应用后删除此方案及不再使用的听写密钥。").flex_1())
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

    pub(super) fn engine_picker(&self, online_only: bool, cx: &mut Context<Self>) -> Div {
        let editor = cx.weak_entity();
        let profile = self.draft.active();
        let id = profile.id.clone();
        let kind = profile.kind.clone();
        let button = Button::new("engine-picker")
            .w_full()
            .h(px(35.))
            .label(profile.label())
            .accessibility_label(format!("识别引擎，{}", profile.label()))
            .dropdown_caret(true)
            .outline()
            .disabled(self.pending.is_some())
            .dropdown_menu(move |menu, _, _| {
                let mut menu = menu.min_w(px(300.));
                for &(value, label) in ASR_ENGINES {
                    if online_only && value == "local" {
                        continue;
                    }
                    let editor = editor.clone();
                    let id = id.clone();
                    menu = menu.item(PopupMenuItem::new(label).checked(value == kind).on_click(
                        move |_, _, cx| {
                            let _ = editor.update(cx, |s, cx| {
                                if s.pending.is_some() || s.draft.asr_active != id {
                                    return;
                                }
                                if s.draft.change_engine(value) {
                                    s.inputs.remove("profile_key");
                                }
                                s.notice = None;
                                cx.notify();
                            });
                        },
                    ));
                }
                menu
            });
        div()
            .flex()
            .items_center()
            .gap(px(12.))
            .child(
                div()
                    .w(px(114.))
                    .flex_none()
                    .text_size(px(14.))
                    .child("识别引擎"),
            )
            .child(self.focus_row().flex_1().min_w_0().child(button))
    }

    pub(super) fn online_credentials(
        &mut self,
        mut form: Div,
        window: &mut Window,
        cx: &mut Context<Self>,
    ) -> Div {
        let bailian = self.draft.active().bailian();
        if bailian {
            form = form
                .child(if self.draft.active().streaming() {
                    warning(STREAMING_NOTICE)
                } else {
                    warning("结束录音后上传整段音频，可能产生费用。最长 5 分钟，模型自带润色。")
                })
                .child(self.choices("region", |s| &mut s.active_mut().region, REGIONS, cx))
                .child(self.workspace_field("profile_workspace", window, cx));
        } else {
            form = form
                .child(warning(
                    "结束录音后将整段音频发送到下方地址，远程服务可能收费。",
                ))
                .child(self.labeled_field(
                    "profile_url",
                    "服务地址",
                    "https://example.com/v1",
                    window,
                    cx,
                ))
                .child(self.labeled_field("profile_model", "模型 ID", "转写模型名称", window, cx))
                .child(hint("HTTP 连接未经加密，仅用于可信本机或内网。"));
        }
        let note = if self.draft.active().has_key {
            "已配置，留空沿用"
        } else if bailian {
            "填写所选地域的百炼 API Key"
        } else {
            "支持免密的服务可留空"
        };
        form.child(self.labeled_field("profile_key", "API Key", note, window, cx))
            .child(hint(
                "密钥保存在本机 .env 文件中。更换服务商、地址、地域或业务空间后需重新填写。",
            ))
    }

    pub(super) fn engine(&mut self, window: &mut Window, cx: &mut Context<Self>) -> Div {
        let kind = self.draft.active().kind.clone();
        let selected = div().flex().flex_col().gap(px(10.)).mb(px(12.))
            .child(self.profile_picker(cx))
            .child(hint("方案分别保存识别引擎、热词、整理规则、服务和模型。复制时仅同一服务地址可沿用已保存的听写密钥。"));
        if self.draft.asr_active == "local" {
            return div()
                .child(selected)
                .child(
                    section("本地默认").child(
                        panel()
                            .child(row(
                                "本地模型",
                                "音频在本机识别。语言和默认模型目录由所有方案共用。",
                                self.link("asr", "本地识别设置", cx),
                            ))
                            .child(divider())
                            .child(row(
                                "上屏前处理",
                                "每套方案可单独选择清理方式。",
                                self.link("service", "文字整理", cx),
                            )),
                    ),
                )
                .child(hint("使用在线听写时，请新建或复制方案，再选择识别引擎。").mb(px(16.)));
        }
        let mut form = panel()
            .py(px(15.))
            .gap(px(12.))
            .child(self.labeled_field("profile_name", "方案名称", "输入方案名称", window, cx))
            .child(self.engine_picker(false, cx));
        if kind == "local" {
            form = form
                .child(
                    div()
                        .flex()
                        .items_center()
                        .gap(px(8.))
                        .child(div().flex_1().min_w_0().child(self.field(
                            "profile_folder",
                            "留空使用默认模型目录",
                            false,
                            window,
                            cx,
                        )))
                        .child(self.command("browse_profile", "浏览…", cx)),
                )
                .child(hint(
                    "目录留空时使用默认目录。识别语言和本地定稿引擎由所有方案共用。",
                ));
        } else {
            form = self
                .online_credentials(form, window, cx)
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
                .when(self.draft.active().supports_dialect(), |el| {
                    el.child(self.switch(
                        "保留方言表达",
                        "关闭时将方言转为普通话。",
                        |s| &mut s.active_mut().keep_dialect,
                        cx,
                    ))
                })
                .child(self.switch(
                    "服务失败后用本地模型重试",
                    "仅当前方案生效。重试固定使用快速 CPU。",
                    |s| &mut s.active_mut().fallback,
                    cx,
                ));
            if self.draft.active().fallback {
                form = form
                    .child(divider())
                    .child("本地定稿引擎 · 全局")
                    .child(hint("所有本地方案共用，不影响在线失败重试。"))
                    .child(self.local_engine(window, cx));
            }
            if kind == "qwen_message" {
                form = form
                    .child(divider())
                    .child(self.switch(
                        "返回中间结果",
                        "预览可能大幅改写。关闭后只返回定稿段。显示仍需开启全局预览，保留方言仅对定稿生效。",
                        |s| &mut s.active_mut().intermediate_result_enabled,
                        cx,
                    ))
                    .child(self.switch(
                        "百炼去语气词并润色",
                        "两项绑定，可能改变原意。开启后即使选原文也只收到润色定稿，无法恢复未经润色的识别稿。",
                        |s| &mut s.active_mut().disfluency_removal_enabled,
                        cx,
                    ))
                    .when(self.draft.active().disfluency_removal_enabled, |el| {
                        el.child(warning("本地或模型整理仍会按方案再次处理。只用百炼润色时，请将文字整理设为原文。"))
                    });
            }
            if self.draft.active().qwen_live() {
                form = form
                    .child(divider())
                    .child("识别语种提示")
                    .child(self.choices(
                        "live_language",
                        |s| &mut s.active_mut().live_language,
                        &[("", "自动"), ("zh", "中文"), ("en", "英语"), ("zh,en", "中英"),
                          ("ja", "日语"), ("ko", "韩语"), ("pt", "葡语"), ("es", "西语"), ("id", "印尼语")],
                        cx,
                    ))
                    .when(kind == "qwen_message", |el| {
                        el.child(hint("中间结果仅支持以上七种语言。其他语言请选择自动，等待定稿。"))
                    })
                    .child("断句停顿 · 毫秒")
                    .child(self.choices(
                        "live_silence",
                        |s| &mut s.active_mut().live_silence,
                        &[("400", "400"), ("", "默认 800"), ("1200", "1200"), ("1800", "1800")],
                        cx,
                    ))
                    .child(hint("停顿较长时可调大，减少句中切断，但首段定稿可能更晚。"))
                    .child(self.switch(
                        "近场拾音",
                        "耳麦或贴近话筒时可开启，关闭使用默认远场检测。",
                        |s| &mut s.active_mut().near_field,
                        cx,
                    ));
                form = form
                    .child(divider())
                    .child(self.switch(
                        "启用本方案在线热词",
                        "开启后，听写时仅将下方词条随音频发给阿里云百炼。原文模式也生效。只发送已填写或手动导入的词条。",
                        |s| &mut s.active_mut().online_hotwords_enabled,
                        cx,
                    ))
                    .when(self.draft.active().online_hotwords_enabled, |el| el
                    .child(self.button("import-terms",cx,|s,_|s.tool_request("hotwords_import",serde_json::json!({"words":s.draft.active().online_hotwords}))).text_color(rgb(ACCENT)).child("从当前个人词库预览导入…"))
                    .child(self.labeled_field(
                        "profile_hotwords",
                        "在线热词",
                        "用逗号分隔，例如 云棉，澜霁",
                        window,
                        cx,
                    ))
                    .child(hint("词条保存在本机配置中，测试连接不发送。最多 2000 词，普通权重 4。含中文等非 ASCII 字符时每词最多 15 字符，纯 ASCII 最多 7 段。"))
                    )
                    .when(self.draft.active().region == "新加坡", |el| {
                        el.child(warning("新加坡子业务空间暂不支持热词，请在主业务空间使用。"))
                    });
            }
        }
        div().child(selected).child(
            section("编辑方案").child(form).child(
                div()
                    .flex()
                    .justify_between()
                    .items_center()
                    .child(self.link("service", "文字整理", cx))
                    .child(self.deletion(cx)),
            ),
        )
    }
}
