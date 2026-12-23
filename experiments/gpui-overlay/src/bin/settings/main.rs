#![windows_subsystem = "windows"]

mod about;
mod chrome;
mod editing;
mod engines;
mod forms;
mod pages;
mod preferences;
mod protocol;
mod quick;
mod records;
mod setup;
mod stats;
mod tools;

use gpui::{Entity, ScrollHandle};
use gpui_kit::component::input::{InputState, TextareaState};
use gpui_kit::component::scroll::ScrollableElement;
use gpui_kit::component::theme::{Theme, ThemeMode};
use pages::*;
use std::collections::HashMap;
use std::time::Duration;

use gpui::{
    Div, FocusHandle, FontWeight, KeyDownEvent, SharedString, Stateful, TitlebarOptions, Window,
    WindowBounds, WindowOptions, div, prelude::*, px, rgb, size,
};
use protocol::{Profile, Reply, Request, Settings};

const INK: u32 = 0x1c2b40;
const MUTED: u32 = 0x596b80;
const ACCENT: u32 = 0x245fc9;
const TINT: u32 = 0xe4edff;
const LINE: u32 = 0xdfe6ef;
const WHITE: u32 = 0xffffff;
const REGIONS: &[(&str, &str)] = &[("北京", "北京"), ("新加坡", "新加坡")];
// Each entry corresponds to one direct child of the settings scroller. Subsections
// have their own link and validation targets but share a sidebar entry.
const ANCHORS: [(&str, &str, &str); 11] = [
    ("dictate", "常规", "\u{e713}"),
    ("engine", "听写方案", "\u{e8f1}"),
    ("asr", "", ""),
    ("service", "文字整理", "\u{e70f}"),
    ("cleanup", "", ""),
    ("overlay", "浮窗与预览", "\u{e8a4}"),
    ("dictionary", "个人词库", "\u{e8f9}"),
    ("stats", "听写统计", "\u{e9d2}"),
    ("lab", "实验室", "\u{e9d9}"),
    ("debug", "调试与语料", "\u{e90f}"),
    ("privacy", "隐私与数据", "\u{e72e}"),
];

gpui::actions!(settings, [RevealFocused]);

fn visible_anchor(scroll: &ScrollHandle) -> &'static str {
    let guide = scroll.bounds().top() - scroll.offset().y
        + (scroll.bounds().size.height * 0.2).min(px(96.));
    ANCHORS
        .iter()
        .enumerate()
        .rev()
        .find(|(i, _)| scroll.bounds_for_item(*i).is_some_and(|b| b.top() <= guide))
        .map_or("dictate", |(_, anchor)| anchor.0)
}

fn chapter(anchor: &'static str) -> &'static str {
    match anchor {
        "asr" => "engine",
        "cleanup" => "service",
        _ => anchor,
    }
}

#[derive(PartialEq, Eq, Copy, Clone)]
enum ProbePhase {
    Preparing,
    Confirm,
    Running,
}

struct Probe {
    id: u64,
    phase: ProbePhase,
    draft: Settings,
    message: String,
    service: &'static str,
}

struct Editor {
    tools: tools::Tools,
    records: records::Records,
    standalone: bool,
    stats: stats::StatsView,
    quick: Option<setup::Quick>,
    branding: chrome::Branding,
    window_icons: chrome::WindowIcons,
    draft: Settings,
    saved: Settings,
    settings_scroll: ScrollHandle,
    restore_anchor: Option<(usize, gpui::Pixels)>,
    tool_scroll: ScrollHandle,
    content_focus: FocusHandle,
    refocus: bool,
    pending: Option<&'static str>,
    probe: Option<Probe>,
    next_probe_id: u64,
    selecting_device: bool,
    deleting: bool,
    inputs: HashMap<&'static str, Entity<InputState>>,
    prompt: Option<Entity<TextareaState>>,
    smart_prompt: Option<Entity<TextareaState>>,
    preview: String,
    preview_action: &'static str,
    notice: Option<(String, bool)>,
    focus: FocusHandle,
}

impl Editor {
    fn probe_control(&self, id: u64, action: &'static str) -> std::io::Result<()> {
        Request {
            protocol: 3,
            action,
            page: visible_anchor(&self.settings_scroll),
            probe_id: Some(id),
            settings: None,
        }
        .send(std::io::stdout().lock())
    }

    fn stop_probe(&mut self) {
        if let Some(probe) = self.probe.take() {
            let _ = self.probe_control(probe.id, "cancel_probe");
            self.notice = Some(("已取消测试。".into(), false));
        }
    }

    // The window can always recover even if the host never sends a reply.
    fn watch_probe(&self, id: u64, phase: ProbePhase, cx: &mut Context<Self>) {
        cx.spawn(async move |this, cx| {
            cx.background_executor()
                .timer(Duration::from_secs(10))
                .await;
            let _ = this.update(cx, |editor, cx| {
                if editor
                    .probe
                    .as_ref()
                    .is_some_and(|p| p.id == id && p.phase == phase)
                {
                    editor.stop_probe();
                    editor.notice =
                        Some(("测试连接超时（10 秒），请检查网络或服务状态。".into(), true));
                    cx.notify();
                }
            });
        })
        .detach();
    }

    fn confirm_probe(&mut self, id: u64, cx: &mut Context<Self>) {
        let Some(probe) = self.probe.as_mut() else {
            return;
        };
        if probe.id != id || probe.phase != ProbePhase::Confirm || self.draft != probe.draft {
            return;
        }
        probe.phase = ProbePhase::Running;
        probe.message = format!("正在测试{}连接，最多等待 10 秒…", probe.service);
        if self.probe_control(id, "confirm_probe").is_err() {
            self.probe = None;
            self.notice = Some(("连接已断开，请重新打开设置。".into(), true));
        } else {
            self.watch_probe(id, ProbePhase::Running, cx);
        }
    }

    fn request(&mut self, action: &'static str, cx: &mut Context<Self>) {
        if self.pending.is_some() || self.tools.question.is_some() {
            return;
        }
        self.stop_probe();
        match action {
            "quick" | "quick_first" => {
                self.start_quick(action == "quick_first", cx);
                return;
            }
            "about" => {
                self.open_tool("about");
                return;
            }
            "dsh_models" | "dsh_credentials" => {
                if self.draft != self.saved
                    || self.inputs.iter().any(|(&key, input)| {
                        self.draft.number(key).is_some_and(|(n, ..)| {
                            input.read(cx).value().parse::<i32>().ok() != Some(*n)
                        })
                    })
                {
                    self.notice = Some((
                        "请先应用其他更改，或取消并重新打开设置后再管理授权。".into(),
                        true,
                    ));
                    return;
                }
                self.tool_request(action, serde_json::json!({}));
                return;
            }
            "refresh_rules" | "edit_rules" | "retry_review" | "clear_records" | "clear_keys"
            | "reset_settings" => {
                self.tool_request(action, serde_json::json!({}));
                return;
            }
            "browse_profile" | "browse_model" | "words_import" => return self.browse(action, cx),
            "manage_words" | "review" | "generate" | "license" | "third_party" | "words_prev"
            | "words_next" | "words_clear" => {
                self.tool_request(
                    action,
                    serde_json::json!({
                        "dict_location": self.draft.dict_location,
                        "task": self.tools.review.task,
                    }),
                );
                return;
            }
            _ => {}
        }
        let writing = matches!(action, "apply" | "save");
        let service = matches!(action, "check_service" | "test_service");
        if writing && !self.draft.valid_cleanup() {
            if self.quick.is_none() {
                self.go("cleanup");
            }
            self.notice = Some(("请至少选择一项本机清理规则。".into(), true));
            return;
        }
        if writing || service {
            for (&key, state) in &self.inputs {
                if !writing && key != "llm_timeout" {
                    continue;
                }
                if let Some((_, min, max, label)) = self.draft.number(key) {
                    if !state
                        .read(cx)
                        .value()
                        .parse::<i32>()
                        .is_ok_and(|n| (min..=max).contains(&n))
                    {
                        self.notice =
                            Some((format!("{label}需填写 {min} 到 {max} 的整数。"), true));
                        if self.quick.is_some() {
                            self.quick_step(2);
                            self.notice =
                                Some((format!("{label}需填写 {min} 到 {max} 的整数。"), true));
                            return;
                        }
                        self.go(match key {
                            "max_seconds" => "dictate",
                            "debug_keep" | "history_mb" => "debug",
                            "num_threads" => "asr",
                            _ => "service",
                        });
                        return;
                    }
                }
            }
        }
        self.draft.sync_cleanup();
        let mut outgoing = self.draft.clone();
        if !writing {
            outgoing.service_keys.clear();
            if !service {
                outgoing.llm_key.clear();
            }
            for p in &mut outgoing.asr_profiles {
                if !matches!(action, "test_asr" | "try_voice" | "quick_check")
                    || p.id != outgoing.asr_active
                {
                    p.key.clear();
                }
            }
        }
        let probe_id = matches!(action, "test_asr" | "test_service").then(|| {
            self.next_probe_id += 1;
            self.next_probe_id
        });
        let request = Request {
            protocol: 3,
            action,
            page: visible_anchor(&self.settings_scroll),
            probe_id,
            settings: Some(&outgoing),
        };
        if request.send(std::io::stdout().lock()).is_err() {
            self.notice = Some(("连接已断开，请重新打开设置。".into(), true));
        } else if let Some(id) = probe_id {
            self.notice = None;
            self.probe = Some(Probe {
                id,
                phase: ProbePhase::Preparing,
                draft: self.draft.clone(),
                message: "正在检查连接参数…".into(),
                service: if service {
                    "整理服务"
                } else {
                    "转写服务"
                },
            });
            self.watch_probe(id, ProbePhase::Preparing, cx);
        } else {
            if action == "try_voice"
                && let Some(quick) = self.quick.as_mut()
            {
                quick.result.clear();
            }
            self.pending = Some(action);
            self.notice = None;
        }
        cx.notify();
    }

    fn received(&mut self, reply: Reply, cx: &mut Context<Self>) {
        if let Some(levels) = reply.patch.levels {
            self.records.waiting = false;
            let bands = reply
                .patch
                .indices
                .iter()
                .copied()
                .zip(reply.patch.bands)
                .collect();
            let levels = reply.patch.indices.into_iter().zip(levels).collect();
            if self.records.bands != bands || self.records.levels != levels {
                self.records.bands = bands;
                self.records.levels = levels;
                cx.notify();
            }
            return;
        }
        if let Some(page) = reply.navigate {
            self.navigate(&page, cx);
            cx.notify();
            return;
        }
        if let Some(id) = reply.probe_id {
            let Some(probe) = self.probe.as_mut().filter(|p| p.id == id) else {
                return;
            };
            if reply.confirm && reply.ok && probe.phase == ProbePhase::Preparing {
                probe.phase = ProbePhase::Confirm;
                probe.message = reply.message;
            } else {
                self.probe = None;
                self.notice = Some((reply.message, !reply.ok));
            }
            cx.notify();
            return;
        }
        if reply.progress {
            if self.pending.is_some() {
                self.notice = Some((reply.message, false));
                cx.notify();
            }
            return;
        }
        let Some(action) = self.pending.take() else {
            return;
        };
        if let Some(label) = reply.question {
            self.tools.question = Some(tools::Question {
                action,
                label,
                message: reply.message,
                merge: reply.merge,
                cancel: cx.focus_handle().tab_index(0).tab_stop(true),
            });
            cx.notify();
            return;
        }
        if reply.ok {
            if action == "save" {
                cx.quit();
                return;
            }
            if matches!(
                action,
                "apply" | "clear_keys" | "reset_settings" | "dsh_models" | "dsh_credentials"
            ) {
                let Some(settings) = reply.settings.filter(Settings::validate) else {
                    self.notice = Some(("无法读取新配置，请重新打开设置。".into(), true));
                    cx.notify();
                    return;
                };
                self.inputs.clear();
                self.prompt = None;
                self.smart_prompt = None;
                self.preview.clear();
                self.selecting_device = false;
                self.deleting = false;
                self.saved = settings.clone();
                self.draft = settings;
                if self.quick.as_ref().is_some_and(|q| q.first) {
                    cx.quit();
                    return;
                }
                if self.quick.take().is_some() {
                    let _ = tools::send("quick_close", serde_json::json!({}));
                    self.go("engine");
                }
            }
            let mut patch = reply.patch;
            self.record_response(&mut patch);
            if let Some(lines) = patch.stats_summary.take() {
                self.stats.summary = lines;
                self.stats.calls = patch.stats_calls.take().unwrap_or_default();
            }
            if let Some(quick) = self.quick.as_mut() {
                if let Some(status) = patch.trial_status.take() {
                    quick.status = status;
                    self.quick_step(2);
                } else if let Some(text) = patch.trial_text.take() {
                    quick.result = text;
                }
            }
            if action == "download_models" && patch.model_dir.is_some() {
                self.draft.local_available = true;
            }
            self.tool_response(action, &mut patch);
            for (key, value) in [
                ("model_dir", patch.model_dir),
                ("profile_folder", patch.profile_folder),
                ("hotkey", patch.hotkey),
            ] {
                if let Some(value) = value {
                    self.inputs.remove(key);
                    *self.draft.text(key) = value;
                }
            }
            if let Some(status) = patch.status {
                self.saved.status = status.clone();
                self.draft.status = status;
            }
            if let Some(status) = patch.archive_status {
                self.saved.archive_status = status.clone();
                self.draft.archive_status = status;
            }
            if let Some(text) = patch
                .prompt_preview
                .filter(|_| matches!(action, "smart_prompt" | "preview_prompt"))
            {
                self.preview_action = action;
                self.preview = text;
            }
        }
        self.notice = (!reply.message.is_empty())
            .then_some((reply.message, !reply.ok && action != "dismiss"));
        cx.notify();
    }

    fn go(&mut self, page: &str) {
        self.refocus = self.tools.page.is_some();
        self.tools.page = None;
        let index = ANCHORS.iter().position(|p| p.0 == page).unwrap_or(0);
        self.settings_scroll.scroll_to_top_of_item(index);
        self.selecting_device = false;
        self.deleting = false;
    }

    fn scroll(&self) -> &ScrollHandle {
        if self.tools.page.is_some() {
            &self.tool_scroll
        } else {
            &self.settings_scroll
        }
    }

    // Only Tab requests a reveal. A wheel gesture must be free to move away
    // from a focused control without the next frame pulling it back into view.
    fn focus_row(&self) -> Div {
        let scroll = self.scroll().clone();
        let content = self.content_focus.clone();
        let bounds = std::rc::Rc::new(std::cell::Cell::new(None));
        let measured = bounds.clone();
        div()
            .on_children_prepainted(move |children, _, _| measured.set(children.first().copied()))
            .on_action(move |_: &RevealFocused, window, cx| {
                if !content.contains_focused(window, cx) {
                    return;
                }
                let Some(row) = bounds.get() else { return };
                let view = scroll.bounds();
                let mut offset = scroll.offset();
                if row.top() < view.top() + px(22.) {
                    offset.y += view.top() + px(22.) - row.top();
                } else if row.bottom() > view.bottom() - px(22.) {
                    offset.y += view.bottom() - px(22.) - row.bottom();
                } else {
                    return;
                }
                scroll.set_offset(offset);
                window.refresh();
            })
    }

    fn button(
        &self,
        id: impl Into<SharedString>,
        cx: &mut Context<Self>,
        click: impl Fn(&mut Self, &mut Context<Self>) + 'static,
    ) -> Stateful<Div> {
        self.focus_row()
            .id(id.into())
            .flex_none()
            .flex()
            .items_center()
            .justify_center()
            .rounded(px(7.))
            .border_1()
            .border_color(gpui::rgba(0))
            .when(self.pending.is_none(), |el| {
                el.tab_index(0)
                    .cursor_pointer()
                    .focus_visible(|s| s.border_color(rgb(0xe18e21)))
                    .on_click(cx.listener(move |editor, _, _, cx| {
                        if editor.pending.is_none() {
                            click(editor, cx);
                            cx.notify();
                        }
                    }))
            })
    }

    fn sidebar(&mut self, window: &Window, cx: &mut Context<Self>) -> gpui::AnyElement {
        let compact = window.viewport_size().height < px(540.);
        let selected = match self.tools.page {
            Some(("manage_words", _)) => "dictionary",
            Some(("review", _)) => "service",
            Some(_) => "about",
            None => chapter(visible_anchor(&self.settings_scroll)),
        };
        let mut side = div()
            .id("sidebar")
            .overflow_y_scroll()
            .flex_none()
            .w(px(178.))
            .h_full()
            .flex()
            .flex_col()
            .bg(rgb(0xf3f6fb))
            .border_r_1()
            .border_color(rgb(LINE))
            .px(px(13.))
            .py(px(if compact { 10. } else { 16. }))
            .gap(px(if compact { 3. } else { 5. }))
            .child(self.branding.sidebar_header(window, cx, compact));
        for (id, label, glyph) in ANCHORS
            .into_iter()
            .filter(|(_, title, _)| !title.is_empty())
            .chain([("about", "关于", "\u{e946}")])
        {
            if id == "privacy" {
                side = side
                    .child(div().flex_1().min_h(px(8.)))
                    .child(divider().flex_none().mb(px(5.)));
            }
            side = side.child(
                self.button(id, cx, move |editor, cx| editor.navigate(id, cx))
                    .h(px(if compact { 36. } else { 41. }))
                    .justify_start()
                    .pl(px(13.))
                    .gap(px(12.))
                    .when(selected == id, |s| {
                        s.bg(rgb(TINT))
                            .text_color(rgb(ACCENT))
                            .font_weight(FontWeight::SEMIBOLD)
                    })
                    .when(selected != id, |s| s.hover(|s| s.bg(rgb(0xe9eef6))))
                    .child(icon(glyph))
                    .child(label),
            );
        }
        side.into_any_element()
    }

    fn profile_bar(&self, cx: &mut Context<Self>) -> Div {
        let profile = self.draft.active();
        div()
            .flex()
            .min_w_0()
            .items_center()
            .gap(px(12.))
            .child(chrome::caption(
                hint("正在编辑的方案")
                    .pl(px(24.))
                    .flex_none()
                    .h_full()
                    .flex()
                    .items_center(),
            ))
            .child(self.profile_dropdown(cx))
            .child(chrome::caption(
                hint(profile.label())
                    .min_w_0()
                    .truncate()
                    .h_full()
                    .flex()
                    .items_center(),
            ))
    }

    fn link(
        &self,
        page: &'static str,
        label: &'static str,
        cx: &mut Context<Self>,
    ) -> Stateful<Div> {
        self.button(format!("link-{page}-{label}"), cx, move |s, _| s.go(page))
            .gap(px(7.))
            .px(px(12.))
            .h(px(34.))
            .text_size(px(14.))
            .text_color(rgb(ACCENT))
            .hover(|s| s.bg(rgb(TINT)))
            .child(label)
            .child(icon("\u{e76c}").text_size(px(12.)))
    }

    fn command(
        &self,
        action: &'static str,
        label: &'static str,
        cx: &mut Context<Self>,
    ) -> Stateful<Div> {
        self.button(action, cx, move |s, cx| s.request(action, cx))
            .px(px(12.))
            .h(px(34.))
            .text_size(px(14.))
            .border_color(rgb(LINE))
            .bg(rgb(WHITE))
            .text_color(rgb(ACCENT))
            .hover(|s| s.bg(rgb(TINT)))
            .child(label)
    }

    fn footer(&self, cx: &mut Context<Self>) -> Div {
        let dirty = self.draft != self.saved;
        let (message, error) = if let Some(action) = self.pending {
            (
                match action {
                    "record_hotkey" => "请在 4 秒内同时按住要录制的键…",
                    "selftest" => "请在 3 秒内按下要检查的键…",
                    "download_models" => self
                        .notice
                        .as_ref()
                        .map(|(s, _)| s.as_str())
                        .unwrap_or("正在下载模型…"),
                    _ => "处理中…",
                }
                .to_owned(),
                false,
            )
        } else if let Some(probe) = &self.probe {
            (probe.message.clone(), false)
        } else {
            self.notice
                .clone()
                .unwrap_or_else(|| (if dirty { "有未应用的更改" } else { "" }.into(), false))
        };
        let mut bar = div()
            .flex_none()
            .flex()
            .items_center()
            .gap(px(9.))
            .px(px(26.))
            .py(px(16.))
            .border_t_1()
            .border_color(rgb(LINE))
            .child(
                div()
                    .id("message")
                    .flex_1()
                    .min_w_0()
                    .max_h(px(78.))
                    .overflow_y_scroll()
                    .text_size(px(13.))
                    .line_height(px(19.))
                    .text_color(rgb(if error { 0xb33922 } else { MUTED }))
                    .child(message),
            );
        if self.pending == Some("download_models") {
            return bar.child(
                div()
                    .id("cancel-download")
                    .cursor_pointer()
                    .text_color(rgb(ACCENT))
                    .on_click(cx.listener(|s, _, _, cx| {
                        if s.pending == Some("download_models") {
                            let request = Request {
                                protocol: 3,
                                action: "cancel_download",
                                page: "asr",
                                probe_id: None,
                                settings: None,
                            };
                            let message = if request.send(std::io::stdout().lock()).is_ok() {
                                "正在取消，等待当前网络请求结束…"
                            } else {
                                "连接已断开，请关闭设置。"
                            };
                            s.notice = Some((message.into(), false));
                            cx.notify();
                        }
                    }))
                    .child("取消下载"),
            );
        }
        if self.tools.page.is_some() && self.probe.is_none() {
            return bar.child(
                self.button("back", cx, |s, _| s.back())
                    .h(px(36.))
                    .px(px(16.))
                    .border_color(rgb(LINE))
                    .hover(|el| el.bg(rgb(TINT)))
                    .child(if self.tools.document_open() {
                        "返回关于"
                    } else {
                        "返回设置"
                    }),
            );
        }
        if let Some(probe) = &self.probe {
            let id = probe.id;
            bar = bar.child(
                self.button("cancel-probe", cx, |s, _| s.stop_probe())
                    .h(px(36.))
                    .px(px(12.))
                    .border_color(rgb(LINE))
                    .hover(|s| s.bg(rgb(TINT)))
                    .child("取消测试"),
            );
            if probe.phase == ProbePhase::Confirm {
                bar = bar.child(
                    self.button("confirm-probe", cx, move |s, cx| s.confirm_probe(id, cx))
                        .h(px(36.))
                        .px(px(12.))
                        .bg(rgb(ACCENT))
                        .text_color(rgb(WHITE))
                        .hover(|s| s.bg(rgb(0x194da8)))
                        .child("确认发送"),
                );
            }
            return bar.child(
                self.button("close-settings", cx, |_, cx| cx.quit())
                    .h(px(36.))
                    .px(px(12.))
                    .border_color(rgb(LINE))
                    .hover(|s| s.bg(rgb(TINT)))
                    .child("关闭设置"),
            );
        }
        for (label, action) in [
            ("应用", Some("apply")),
            ("取消", None),
            ("确定", Some("save")),
        ] {
            let primary = action == Some("save");
            bar = bar.child(
                self.button(label, cx, move |s, cx| match action {
                    None => cx.quit(),
                    Some(action) => s.request(action, cx),
                })
                .h(px(36.))
                .w(px(76.))
                .when(action == Some("apply"), |s| s.mr(px(16.)))
                .child(label)
                .when(primary, |s| {
                    s.bg(rgb(ACCENT))
                        .text_color(rgb(WHITE))
                        .hover(|s| s.bg(rgb(0x194da8)))
                })
                .when(!primary, |s| {
                    s.border_color(rgb(LINE)).hover(|s| s.bg(rgb(0xf4f7fc)))
                }),
            );
        }
        bar
    }
}

fn icon(glyph: &'static str) -> Div {
    div()
        .font_family("Segoe MDL2 Assets")
        .text_size(px(16.))
        .font_weight(FontWeight::NORMAL)
        .child(glyph)
}

fn heading(title: &'static str) -> Div {
    div()
        .text_size(px(23.))
        .line_height(px(32.))
        .font_weight(FontWeight::BOLD)
        .mb(px(14.))
        .child(title)
}

impl Editor {
    fn contents(&mut self, window: &mut Window, cx: &mut Context<Self>) -> Div {
        let scroll = self.scroll().clone();
        let mut area = div();
        let id = if let Some((id, title)) = self.tools.page {
            let contents = match id {
                "quick" => self.quick_page(window, cx),
                "manage_words" => self.word_page(window, cx),
                "review" => self.review_page(window, cx),
                "history" => self.history_page(cx),
                "about" => self.about_page(window, cx),
                _ => self.document_page(),
            };
            area = area.child(
                div()
                    .flex_none()
                    .pt(px(22.))
                    .pb(px(14.))
                    .when(!matches!(id, "about" | "quick"), |s| {
                        s.child(heading(title))
                    })
                    .child(contents),
            );
            id
        } else {
            let selected = chapter(visible_anchor(&scroll));
            let measured = scroll.clone();
            let restore = self.restore_anchor.take();
            area = area.on_children_prepainted(move |_, window, _| {
                if let Some((index, top)) = restore {
                    if let Some(bounds) = measured.bounds_for_item(index) {
                        let mut offset = measured.offset();
                        offset.y = top - bounds.top();
                        measured.set_offset(offset);
                        window.on_next_frame(|window, _| window.refresh());
                    }
                }
                // Anchor jumps and reflow only have their final offset after layout.
                if chapter(visible_anchor(&measured)) != selected {
                    window.on_next_frame(|window, _| window.refresh());
                }
            });
            for (id, title, _) in ANCHORS {
                let controls = match id {
                    "dictate" => self.dictate(window, cx),
                    "engine" => self.engine(window, cx),
                    "asr" => {
                        if self.draft.active().kind == "local"
                            || self.draft.active().fallback
                            || (!self.draft.active().streaming()
                                && self.draft.partial_enabled
                                && self.draft.overlay_enabled)
                        {
                            self.recognize(window, cx)
                        } else {
                            div()
                        }
                    }
                    "service" => self.cleanup(window, cx),
                    "cleanup" => {
                        if self.draft.smart_mode() {
                            self.service(window, cx)
                        } else {
                            div()
                        }
                    }
                    "overlay" => self.overlay(window, cx),
                    "dictionary" => self.dictionary(window, cx),
                    "stats" => self.stats_panel(window, cx),
                    "lab" => panel().child(row(
                        "按键自检",
                        "在三秒内按下组合键，确认左右修饰键能否被识别。",
                        self.command("selftest", "开始自检", cx),
                    )),
                    "debug" => self.debug(window, cx),
                    "privacy" => self.privacy(window, cx),
                    _ => unreachable!(),
                };
                area = area.child(
                    div()
                        .id(id)
                        .flex_none()
                        .min_w_0()
                        .when(!title.is_empty(), |s| {
                            s.mt(px(12.))
                                .pt(px(16.))
                                .border_t_1()
                                .border_color(rgb(LINE))
                                .child(heading(title))
                        })
                        .when(id == "privacy", |s| s.min_h_full())
                        .child(controls),
                );
            }
            "settings"
        };
        div()
            .flex_1()
            .min_h_0()
            .relative()
            .child(
                area.id(id)
                    .size_full()
                    .flex()
                    .flex_col()
                    .px(px(if window.viewport_size().width < px(800.) {
                        18.
                    } else {
                        26.
                    }))
                    .track_focus(&self.content_focus)
                    .overflow_y_scroll()
                    .restrict_scroll_to_axis()
                    .track_scroll(&scroll),
            )
            .vertical_scrollbar(&scroll)
    }

    fn key_down(&mut self, event: &KeyDownEvent, window: &mut Window, cx: &mut Context<Self>) {
        let stroke = &event.keystroke;
        match stroke.key.as_str() {
            "tab" => {
                if stroke.modifiers.shift {
                    window.focus_prev(cx);
                } else {
                    window.focus_next(cx);
                }
                window.dispatch_action(Box::new(RevealFocused), cx);
            }
            "escape" if self.tools.question.is_some() => self.answer("dismiss"),
            _ if self.tools.question.is_some() => return,
            "escape" if self.pending == Some("try_voice") => self.stop_trial(),
            "escape" if self.probe.is_some() => self.stop_probe(),
            "escape" if self.quick.is_some() && self.pending.is_none() => self.cancel_quick(cx),
            "escape" if self.standalone && self.pending.is_none() => cx.quit(),
            "escape" if self.tools.page.is_some() && self.pending.is_none() => self.back(),
            "escape" if self.pending.is_none() => cx.quit(),
            "s" if stroke.modifiers.control && self.tools.page.is_none() => {
                self.request("save", cx)
            }
            "pageup" | "pagedown" => {
                let scroll = self.scroll();
                let mut offset = scroll.offset();
                let step = scroll.bounds().size.height * 0.85;
                offset.y += if stroke.key == "pageup" { step } else { -step };
                scroll.set_offset(offset);
            }
            _ => return,
        }
        cx.stop_propagation();
        cx.notify();
    }
}

impl Render for Editor {
    fn render(&mut self, window: &mut Window, cx: &mut Context<Self>) -> impl IntoElement {
        self.window_icons.update(window);
        if self.probe.as_ref().is_some_and(|p| p.draft != self.draft) {
            self.stop_probe();
        }
        let root = div()
            .size_full()
            .flex()
            .bg(rgb(WHITE))
            .text_color(rgb(INK))
            .font_family("Microsoft YaHei UI")
            .text_size(px(15.))
            .line_height(px(23.))
            .track_focus(&self.focus)
            .on_key_down(cx.listener(Self::key_down));
        if let Some(q) = &self.tools.question {
            if !q.cancel.is_rendered(window) {
                window.focus(&q.cancel, cx);
            }
            return root
                .flex_col()
                .child(chrome::title_row(window, None))
                .child(div().flex_1().min_h_0().child(self.confirmation(q, cx)));
        }
        if std::mem::take(&mut self.refocus) || window.focused(cx).is_none() {
            window.focus(&self.focus, cx);
        }
        if self.quick.is_some() {
            return root
                .flex_col()
                .child(chrome::title_row(window, None))
                .child(self.quick_header(window))
                .child(self.contents(window, cx))
                .child(self.quick_footer(cx));
        }
        if !matches!(self.tools.page, Some(("about", _))) {
            self.branding.visible.set(false);
        }
        if self.standalone {
            return root
                .flex_col()
                .child(chrome::title_row(window, None))
                .child(self.workbar(cx))
                .child(self.contents(window, cx))
                .child(
                    hint(if self.pending.is_some() {
                        "处理中…".to_string()
                    } else {
                        self.notice.clone().unwrap_or_default().0
                    })
                    .px(px(24.))
                    .py(px(12.)),
                );
        }
        root.child(self.sidebar(window, cx)).child(
            div()
                .flex_1()
                .min_w_0()
                .flex()
                .flex_col()
                .h_full()
                .child(chrome::title_row(
                    window,
                    self.tools.page.is_none().then(|| self.profile_bar(cx)),
                ))
                .child(self.contents(window, cx))
                .child(self.footer(cx)),
        )
    }
}

fn main() -> std::io::Result<()> {
    let (settings, rx) = protocol::connect()?;
    gpui_kit::application()
        .with_assets(gpui_kit::assets::Assets)
        .run(move |cx| {
            gpui_kit::init(cx);
            cx.set_reduce_motion(chrome::reduce_motion());
            Theme::change(ThemeMode::Light, None, cx);
            let options = WindowOptions {
                window_bounds: Some(WindowBounds::centered(None, size(px(894.), px(660.)), cx)),
                window_min_size: Some(size(px(746.), px(462.))),
                titlebar: Some(TitlebarOptions {
                    title: Some(
                        if matches!(
                            settings.initial_page.as_str(),
                            "history" | "review" | "retry_review"
                        ) {
                            "鲸尾 · 听写工作台"
                        } else {
                            "Cetoura 设置"
                        }
                        .into(),
                    ),
                    appears_transparent: true,
                    ..Default::default()
                }),
                ..Default::default()
            };
            let opening = gpui_kit::open_window(options, cx, move |window, cx| {
                cx.new(|cx| {
                    let focus = cx.focus_handle();
                    window.focus(&focus, cx);
                    cx.spawn_in(window, async move |this, cx| {
                        while let Ok(reply) = rx.recv().await {
                            if this
                                .update(cx, |editor: &mut Editor, cx| editor.received(reply, cx))
                                .is_err()
                            {
                                return;
                            }
                        }
                        let _ = this.update(cx, |_, cx| cx.quit());
                    })
                    .detach();
                    let mut editor = Editor {
                        tools: tools::Tools::default(),
                        records: Default::default(),
                        standalone: matches!(
                            settings.initial_page.as_str(),
                            "history" | "review" | "retry_review"
                        ),
                        stats: stats::StatsView::default(),
                        quick: None,
                        window_icons: chrome::WindowIcons::default(),
                        branding: chrome::Branding::new(settings.initial_page == "about"),
                        saved: settings.clone(),
                        draft: settings.clone(),
                        settings_scroll: ScrollHandle::new(),
                        restore_anchor: None,
                        tool_scroll: ScrollHandle::new(),
                        content_focus: cx.focus_handle().tab_stop(false),
                        refocus: false,
                        selecting_device: false,
                        deleting: false,
                        inputs: HashMap::new(),
                        prompt: None,
                        smart_prompt: None,
                        preview: String::new(),
                        preview_action: "",
                        pending: None,
                        probe: None,
                        next_probe_id: 0,
                        notice: None,
                        focus,
                    };
                    if !editor.standalone {
                        cx.spawn(async move |this, cx| {
                            loop {
                                cx.background_executor()
                                    .timer(Duration::from_millis(32))
                                    .await;
                                if this.update(cx, |s, _| s.poll_meters()).is_err() {
                                    break;
                                }
                            }
                        })
                        .detach();
                    }
                    editor.navigate(&settings.initial_page, cx);
                    editor
                })
            });
            cx.spawn(async move |_| {
                opening.await.expect("Cannot open settings");
            })
            .detach();
            cx.on_window_closed(|cx, _| cx.quit()).detach();
        });
    Ok(())
}
