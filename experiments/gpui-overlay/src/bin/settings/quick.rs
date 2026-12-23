use super::*;

#[derive(Clone, Copy, PartialEq, Eq)]
enum LocalModel {
    Ready,
    Missing,
    Changed,
}

fn local_model(draft: &Settings, saved: &Settings) -> LocalModel {
    let p = draft.active();
    let (changed, available) = if p.folder.is_empty() {
        (draft.model_dir != saved.model_dir, draft.local_available)
    } else {
        let unchanged = saved
            .asr_profiles
            .iter()
            .any(|s| s.id == p.id && s.folder == p.folder);
        (!unchanged, p.folder_available)
    };
    if changed {
        LocalModel::Changed
    } else if available {
        LocalModel::Ready
    } else {
        LocalModel::Missing
    }
}

fn check_recognition(draft: &Settings, saved: &Settings) -> Result<(), String> {
    let p = draft.active();
    if p.kind == "local" {
        return if local_model(draft, saved) == LocalModel::Missing {
            Err("请选择已有模型目录，或先下载模型。也可以改用在线识别。".into())
        } else {
            Ok(())
        };
    }
    if p.name.trim().is_empty()
        || draft
            .asr_profiles
            .iter()
            .any(|other| other.id != p.id && other.name.trim() == p.name.trim())
    {
        return Err("请填写未被使用的方案名称。".into());
    }
    if !p.key.trim().bytes().all(|c| c.is_ascii_graphic()) {
        return Err("请检查 API Key 中是否包含空格、换行或非英文字符。".into());
    }
    if p.bailian() {
        let workspace = p.workspace.trim();
        if (p.region != "北京" && workspace.is_empty())
            || workspace.len() > 63
            || workspace.starts_with('-')
            || workspace.ends_with('-')
            || !workspace
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || b == b'-')
        {
            return Err("请检查百炼业务空间 ID。新加坡需要填写业务空间 ID。".into());
        }
        if !p.has_key && p.key.trim().is_empty() {
            return Err("请填写所选地域和业务空间的听写 API Key。".into());
        }
    } else if p.kind != "openai" || p.url.trim().is_empty() || p.model.trim().is_empty() {
        return Err("请填写兼容转写服务地址和模型 ID。".into());
    }
    Ok(())
}

fn original_mode<'a>(before: &'a Settings, id: &str) -> Option<&'a str> {
    if before.asr_active == id {
        Some(&before.cleanup)
    } else {
        before
            .asr_profiles
            .iter()
            .find(|p| p.id == id)
            .map(|p| p.cleanup.as_str())
    }
}

impl Editor {
    pub(super) fn quick_next(&self) -> Result<(), String> {
        check_recognition(&self.draft, &self.saved)
    }

    // Only the selected profile is being configured. A discarded online choice
    // must not survive as an extra row or leave a typed key in the apply request.
    fn quick_select(&mut self, id: Option<&str>) {
        let Some(quick) = self.quick.as_ref() else {
            return;
        };
        if id == Some(self.draft.asr_active.as_str()) {
            return;
        }
        let first = quick.first;
        let mut original = quick.before.clone();
        if self.draft.model_dir == original.model_dir {
            original.local_available = self.draft.local_available;
        } else {
            self.inputs.remove("model_dir");
        }
        self.inputs
            .retain(|key, _| !key.starts_with("profile_") && !key.starts_with("llm_"));
        self.draft = original;
        if let Some(id) = id {
            self.select_profile(id);
        } else {
            self.add_profile(false);
            self.draft.change_engine("qwen");
            // Existing manual tray tasks still need the user's chosen service.
            // Natural dictation itself never enables automatic model use.
            let before = &self.quick.as_ref().unwrap().before;
            if before.llm_enabled {
                self.draft.select_provider(&before.provider);
                self.draft.llm_model.clone_from(&before.llm_model);
                self.draft
                    .llm_local_model
                    .clone_from(&before.llm_local_model);
                self.draft.llm_qwen_model.clone_from(&before.llm_qwen_model);
            }
        }
        if first || id.is_none() {
            self.draft.recommend_natural();
        }
    }

    fn quick_option(
        &self,
        id: impl Into<SharedString>,
        label: impl Into<SharedString>,
        selected: bool,
        cx: &mut Context<Self>,
        choose: impl Fn(&mut Self) + 'static,
    ) -> Stateful<Div> {
        let label = label.into();
        self.button(id, cx, move |s, _| {
            if !selected {
                choose(s);
                s.notice = None;
            }
        })
        .aria_label(if selected {
            format!("{label}，已选中")
        } else {
            label.to_string()
        })
        .h(px(38.))
        .px(px(14.))
        .gap(px(7.))
        .max_w_full()
        .border_color(rgb(LINE))
        .bg(rgb(WHITE))
        .when(selected, |s| {
            s.bg(rgb(TINT))
                .text_color(rgb(ACCENT))
                .border_color(rgb(0x95b6f6))
                .child(icon("\u{e73e}").text_size(px(12.)))
        })
        .when(!selected, |s| s.hover(|s| s.bg(rgb(0xf0f5ff))))
        .child(div().min_w_0().max_w(px(240.)).truncate().child(label))
    }

    fn quick_recognition(&mut self, window: &mut Window, cx: &mut Context<Self>) -> Div {
        let d = &self.draft;
        let online = d.active().kind != "local";
        let before = &self.quick.as_ref().unwrap().before;
        let existing = before
            .asr_profiles
            .iter()
            .filter(|p| (p.kind != "local") == online);
        let new_online = online && !existing.clone().any(|p| p.id == d.asr_active);
        let mut page = section("选择识别方式").child(
            div()
                .flex()
                .flex_wrap()
                .gap(px(10.))
                .child(
                    self.quick_option("quick-local", "本地识别", !online, cx, |s| {
                        s.quick_select(Some("local"));
                    }),
                )
                .child(
                    self.quick_option("quick-online", "在线识别", online, cx, |s| {
                        let profile = s
                            .draft
                            .asr_profiles
                            .iter()
                            .find(|p| p.kind != "local")
                            .map(|p| p.id.clone());
                        s.quick_select(profile.as_deref());
                    }),
                ),
        );
        if existing.clone().count() > if online { 0 } else { 1 } {
            let mut profiles = div().flex().flex_wrap().gap(px(8.));
            for p in existing {
                let id = p.id.clone();
                profiles = profiles.child(self.quick_option(
                    format!("quick-profile-{id}"),
                    p.name.clone(),
                    id == d.asr_active,
                    cx,
                    move |s| s.quick_select(Some(&id)),
                ));
            }
            if online {
                profiles = profiles.child(self.quick_option(
                    "quick-create",
                    "新建在线方案",
                    new_online,
                    cx,
                    |s| s.quick_select(None),
                ));
            }
            page = page.child(profiles);
        }
        if !online {
            return page.child(self.quick_local(cx));
        }
        let mut form = panel().py(px(15.)).gap(px(12.));
        if new_online {
            form = form
                .child(self.labeled_field("profile_name", "方案名称", "填写方案名称", window, cx))
                .child(self.engine_picker(true, cx));
        } else {
            form = form.child(d.active().label());
        }
        if self.draft.active().online_hotwords_enabled && self.draft.active().qwen_live()
        {
            form = form.child(hint("此方案已启用在线热词，听写时随音频发送。"));
        }
        if self.draft.active().kind == "qwen_message" {
            form = form.child(hint(if self.draft.active().disfluency_removal_enabled {
                "已开启原生去语气词和润色，原文也可能改意。在听写方案中调整润色和中间结果。"
            } else {
                "可在听写方案中调整中间结果和原生润色。"
            }));
        }
        page.child(self.online_credentials(form, window, cx))
            .child(row(
                "无需本地模型",
                "确认测试后发送 1 秒合成静音，可能计费。切换方案会丢弃此处更改。",
                self.command("test_asr", "测试连接", cx),
            ))
    }

    fn quick_local(&self, cx: &mut Context<Self>) -> Div {
        let p = self.draft.active();
        let custom = !p.folder.is_empty();
        let folder = if custom {
            &p.folder
        } else {
            &self.draft.model_dir
        };
        let action = if custom {
            "browse_profile"
        } else {
            "browse_model"
        };
        let status = local_model(&self.draft, &self.saved);
        let label = match status {
            LocalModel::Ready => "已找到本地识别模型",
            LocalModel::Changed => "已更换目录，下一步检查模型和词表",
            LocalModel::Missing => "此目录缺少模型或词表",
        };
        panel()
            .py(px(12.))
            .gap(px(6.))
            .child("推荐 SenseVoice 快速模型 · 在本机识别，无需 API Key。")
            .child(divider())
            .child(path_row(
                label,
                folder,
                self.command(action, "选择目录…", cx),
            ))
            .when(custom, |el| {
                el.child(self.quick_option(
                    "quick-default",
                    "改用默认模型目录",
                    false,
                    cx,
                    |s| {
                        s.draft.active_mut().folder.clear();
                        s.inputs.remove("profile_folder");
                    },
                ))
            })
            .when(status != LocalModel::Ready, |el| {
                el.child(divider()).child(path_row("基础套件 · 约 240 MB", &self.draft.download_path,
                    self.command("download_models", "下载基础模型…", cx)))
                    .child(hint("确认后访问 huggingface.co，失败时尝试 hf-mirror.com。校验后可填入草稿。"))
            })
            .child(divider())
            .child("定稿引擎 · 全局设置")
            .child(self.choices("backend", |s| &mut s.backend, &[
                ("fast","快速 CPU"), ("cpu","千问 CPU"), ("cuda06","千问 CUDA 0.6B"), ("cuda17","千问 CUDA 1.7B")
            ], cx))
            .child(hint("基础下载不含千问。CPU 另备 qwen3-asr；GPU 需 qwen-fp16 或 qwen-17-fp16、兼容驱动和配套 CUDA 运行库。按 models.md 手动准备完整目录，缺件将回退。"))
    }

    fn quick_cleanup(&mut self, window: &mut Window, cx: &mut Context<Self>) -> Div {
        let d = &self.draft;
        let p = d.active();
        let quick = self.quick.as_ref().unwrap();
        let original = if quick.first {
            None
        } else {
            original_mode(&quick.before, &p.id)
        };
        let mut choices = div()
            .flex()
            .flex_wrap()
            .gap(px(9.))
            .child(self.quick_option(
                "quick-natural",
                "自然听写 · 推荐",
                d.cleanup == "local",
                cx,
                |s| {
                    if !s.draft.pauses && !s.draft.repeats {
                        s.draft.recommend_natural();
                    } else {
                        s.draft.cleanup = "local".into();
                    }
                },
            ))
            .child(self.quick_option(
                "quick-raw",
                "原文 · 不整理",
                d.cleanup == "raw",
                cx,
                |s| {
                    s.draft.cleanup = "raw".into();
                },
            ));
        choices = choices.child(self.quick_option(
            "quick-smart",
            "智能整理",
            d.cleanup == "api",
            cx,
            |s| {
                s.draft.cleanup = "api".into();
                if s.draft.smart.task == "points" {
                    s.draft.smart.task = "polish".into();
                }
            },
        ));
        if let Some(mode @ ("preview" | "off")) = original {
            let label = if mode == "off" {
                "保留兼容模式"
            } else {
                "保留智能整理"
            };
            let mode = mode.to_owned();
            choices = choices.child(self.quick_option(
                "quick-retain",
                label,
                d.cleanup == mode,
                cx,
                move |s| {
                    s.draft.cleanup.clone_from(&mode);
                },
            ));
        }
        let (title, detail) = match d.cleanup.as_str() {
            "raw" => ("原文", "直接输入识别结果，跳过词库、数字转换和文字整理。"),
            "local" if !d.pauses => ("自然听写", "在本机清理口吃和明显重复，保留有意强调。"),
            "local" => (
                "自然听写",
                "在本机清理句中停顿。例如「我觉得，嗯，应该」会变成「我觉得应该」。",
            ),
            "api" => (
                "智能整理 · 自动",
                "每次听写后，文字都会交给当前方案的模型整理。",
            ),
            "preview" => (
                "智能整理 · 手动",
                "先输入原文，在托盘选择「整理上一段」后可生成预览。",
            ),
            _ => ("兼容模式", "保留现有的词库和格式设置。"),
        };
        let mut summary = panel()
            .py(px(16.))
            .gap(px(10.))
            .child(div().font_weight(FontWeight::SEMIBOLD).child(title))
            .child(hint(detail));
        if d.cleanup == "local" {
            let enabled = [
                (d.pauses && d.context, "结合上下文修复断句"),
                (d.pauses && d.repeats, "清理明显重复"),
                (d.normalize_numbers, "转换数字、单位和编号"),
                (d.normalize_cjk_spaces, "去掉中文多余空格"),
                (d.trim_period, "去掉末尾句号"),
            ]
            .into_iter()
            .filter_map(|(on, label)| on.then_some(label))
            .collect::<Vec<_>>();
            if !enabled.is_empty() {
                summary = summary.child(hint(format!("同时{}。", enabled.join("、"))));
            }
        }
        if d.smart_mode() && d.provider != "local" {
            summary = summary.child(warning(format!(
                "使用在线整理服务 {}，会发送文字，可能产生费用。",
                d.provider
            )));
        } else if !d.smart_mode() {
            summary = summary.child(hint("不调用文字模型。识别引擎本身仍可能调整文字。"));
        }
        let page = section("选择上屏前的文字处理方式")
            .child(choices)
            .child(summary)
            .child(hint(format!("{} · {} · {title}", p.name, p.label())))
            .when(p.kind != "local", |el| {
                el.child(warning(if p.streaming() {
                    engines::STREAMING_NOTICE
                } else {
                    "录音结束后将音频发送到识别服务，可能产生费用。"
                }))
            })
            .child(hint(
                "可在「文字整理」修改规则。智能整理需配置服务，自动模式会在每次听写后发送文字和整理要求。",
            ));
        if d.smart_mode() {
            page.child(self.service(window, cx))
        } else {
            page
        }
    }

    fn quick_trial(&self, cx: &mut Context<Self>) -> Div {
        let d = &self.draft;
        let state = self.quick.as_ref().unwrap();
        let usage = match d.mode.as_str() {
            "hold" => "按住说话，松开结束。",
            "toggle" => "按一次开始，再按一次结束。",
            _ => "短按开始，再按结束。也可按住至少 0.35 秒，松开结束。",
        };
        let device = d
            .devices
            .get(d.device as usize)
            .map(String::as_str)
            .unwrap_or("不可用");
        let mic = if d.devices.len() == 1 {
            "未检测到输入设备，请检查系统权限或连接。"
        } else {
            "设备已列出，试说时才会打开麦克风。"
        };
        section("在这里试说一句")
            .child(
                panel()
                    .py(px(15.))
                    .gap(px(10.))
                    .child(format!("麦克风 · {device}"))
                    .child(hint(mic))
                    .child(divider())
                    .child("识别引擎 · 当前草稿")
                    .child(hint(state.status.clone()))
                    .child(row(
                        "试说 5 秒",
                        if d.active().kind == "local" {
                            "只试用本机基础模型。不整理、不上屏、不归档。"
                        } else {
                            "确认后录音并上传，可能计费。不整理、不上屏、不归档。"
                        },
                        self.command("try_voice", "试说…", cx),
                    ))
                    .when(!state.result.is_empty(), |s| {
                        s.child(
                            div()
                                .rounded(px(8.))
                                .p(px(12.))
                                .bg(rgb(TINT))
                                .child(state.result.clone()),
                        )
                    }),
            )
            .child(
                panel()
                    .py(px(15.))
                    .gap(px(8.))
                    .child(format!("应用后使用 {} 听写", d.hotkey))
                    .child(hint(usage))
                    .child(hint("引导期间暂停听写热键。可直接完成，试说不会保存配置。")),
            )
    }

    pub(super) fn quick_page(&mut self, window: &mut Window, cx: &mut Context<Self>) -> Div {
        match self.quick.as_ref().unwrap().step {
            1 => self.quick_recognition(window, cx),
            2 => self.quick_cleanup(window, cx),
            _ => self.quick_trial(cx),
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn sample() -> Settings {
        Settings {
            asr_active: "local".into(),
            cleanup: "off".into(),
            model_dir: "default".into(),
            asr_profiles: vec![
                Profile {
                    id: "local".into(),
                    name: "本地默认".into(),
                    kind: "local".into(),
                    ..Default::default()
                },
                Profile {
                    id: "cloud".into(),
                    name: "云端".into(),
                    kind: "qwen".into(),
                    region: "北京".into(),
                    cleanup: "preview".into(),
                    ..Default::default()
                },
            ],
            ..Default::default()
        }
    }

    #[test]
    fn local_status_only_applies_to_the_checked_folder() {
        let saved = sample();
        let mut draft = saved.clone();
        assert!(check_recognition(&draft, &saved).is_err());
        draft.model_dir = "selected".into();
        assert!(check_recognition(&draft, &saved).is_ok());
        assert!(matches!(local_model(&draft, &saved), LocalModel::Changed));
        draft.model_dir.clone_from(&saved.model_dir);
        draft.local_available = true;
        assert!(check_recognition(&draft, &saved).is_ok());
        let wire = serde_json::to_value(&draft).unwrap();
        assert!(wire.get("local_available").is_none());
        assert!(wire["asr_profiles"][0].get("folder_available").is_none());
    }

    #[test]
    fn online_requires_valid_local_fields_and_keeps_secrets_out_of_errors() {
        let saved = sample();
        let mut draft = saved.clone();
        draft.select("cloud");
        assert!(check_recognition(&draft, &saved).is_err());
        draft.active_mut().key = "secret key".into();
        assert!(
            !check_recognition(&draft, &saved)
                .unwrap_err()
                .contains("secret")
        );
        draft.active_mut().key.clear();
        draft.active_mut().has_key = true;
        assert!(check_recognition(&draft, &saved).is_ok());
        draft.active_mut().region = "新加坡".into();
        assert!(check_recognition(&draft, &saved).is_err());
        draft.change_engine("openai");
        assert!(check_recognition(&draft, &saved).is_err());
        draft.active_mut().url = "http://127.0.0.1:8000/v1".into();
        draft.active_mut().model = "demo".into();
        assert!(check_recognition(&draft, &saved).is_ok());
    }

    #[test]
    fn recommendation_is_local_and_preserves_previous_modes() {
        let before = sample();
        let mut draft = before.clone();
        draft.recommend_natural();
        assert!(draft.pauses && draft.context && draft.repeats && draft.valid_cleanup());
        assert_eq!(draft.cleanup, "local");
        assert!(!draft.llm_enabled && !draft.smart_mode());
        assert_eq!(original_mode(&before, "local"), Some("off"));
        assert_eq!(original_mode(&before, "cloud"), Some("preview"));
        assert_eq!(original_mode(&before, "new"), None);
    }
}
