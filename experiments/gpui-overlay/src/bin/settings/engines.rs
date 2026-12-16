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
    fn select_profile(&mut self, id: &str) {
        self.draft.select(id);
        self.smart_prompt = None;
        self.preview.clear();
        self.advanced = false;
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

    fn engine_picker(&self, cx: &mut Context<Self>) -> Div {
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
            .child(div().flex_1().min_w_0().child(button))
    }

    pub(super) fn engine(&mut self, window: &mut Window, cx: &mut Context<Self>) -> Div {
        let kind = self.draft.active().kind.clone();
        let selected = section("选择方案 · 应用或确定后生效").child(self.profile_picker(cx));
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
                .child(hint(
                    "要使用千问、FunASR 或其他在线服务，请先新建方案，再选择识别引擎。",
                ));
        }
        let mut form = panel()
            .py(px(15.))
            .gap(px(12.))
            .child(self.labeled_field("profile_name", "方案名称", "输入方案名称", window, cx))
            .child(self.engine_picker(cx));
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
            let bailian = self.draft.active().bailian();
            if bailian {
                form = form
                    .child(if self.draft.active().streaming() {
                        warning(STREAMING_NOTICE)
                    } else {
                        hint("结束录音后一次性上传整段音频，最长 5 分钟。模型自带润色。")
                    })
                    .child(self.choices("region", |s| &mut s.active_mut().region, REGIONS, cx))
                    .child(self.workspace_field("profile_workspace", window, cx));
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
            } else if bailian {
                "填写所选地域的百炼 API Key"
            } else {
                "支持免密的服务可留空"
            };
            form = form
                .child(self.labeled_field("profile_key", "API Key", note, window, cx))
                .child(hint(
                    "密钥保存在本机 .env 文件中。更换服务商、地址、地域或业务空间后需重新填写。",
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
                    "关闭后只提示错误。",
                    |s| &mut s.active_mut().fallback,
                    cx,
                ));
            if kind == "qwen_stream" {
                form = form
                    .child(divider())
                    .child(self.switch(
                        "启用本方案在线热词",
                        "开启后，听写时仅将下方词条随音频发给阿里云百炼。原文模式也生效。个人词库和本地热词不会随请求发送。",
                        |s| &mut s.active_mut().online_hotwords_enabled,
                        cx,
                    ))
                    .child(self.labeled_field(
                        "profile_hotwords",
                        "在线热词",
                        "用逗号分隔，例如 云棉，澜霁",
                        window,
                        cx,
                    ))
                    .child(hint("词条保存在本机配置中，测试连接不发送。最多 2000 词，普通权重 4。含中文等非 ASCII 字符时每词最多 15 字符，纯 ASCII 最多 7 段。"))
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
                    .child(self.link("cleanup", "文字整理", cx))
                    .child(self.deletion(cx)),
            ),
        )
    }
}
