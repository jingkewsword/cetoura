#![windows_subsystem = "windows"]

mod editing;
mod engines;
mod forms;
mod pages;
mod preferences;
mod protocol;
mod tools;

use gpui::Entity;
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
const PAGES: [(&str, &str, &str); 8] = [
    ("dictate", "听写", "\u{e720}"),
    ("engine", "听写方案", "\u{e8f1}"),
    ("asr", "识别", "\u{e9d9}"),
    ("cleanup", "文字整理", "\u{e70f}"),
    ("service", "整理服务", "\u{e774}"),
    ("overlay", "浮窗与词库", "\u{e8a4}"),
    ("debug", "调试与语料", "\u{e90f}"),
    ("privacy", "隐私与许可", "\u{e72e}"),
];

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
    draft: Settings,
    saved: Settings,
    page: usize,
    pending: Option<&'static str>,
    probe: Option<Probe>,
    next_probe_id: u64,
    selecting_device: bool,
    deleting: bool,
    inputs: HashMap<&'static str, Entity<InputState>>,
    prompt: Option<Entity<TextareaState>>,
    smart_prompt: Option<Entity<TextareaState>>,
    advanced: bool,
    preview: String,
    notice: Option<(String, bool)>,
    focus: FocusHandle,
}

impl Editor {
    fn probe_control(&self, id: u64, action: &'static str) -> std::io::Result<()> {
        Request {
            protocol: 3,
            action,
            page: PAGES[self.page].0,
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
            "about" => {
                self.open_tool("about");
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
            self.go("cleanup");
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
                        self.go(match key {
                            "max_seconds" => "dictate",
                            "debug_keep" => "debug",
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
            if !service {
                outgoing.llm_key.clear();
            }
            for p in &mut outgoing.asr_profiles {
                if action != "test_asr" || p.id != outgoing.asr_active {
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
            page: PAGES[self.page].0,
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
            self.pending = Some(action);
            self.notice = None;
        }
        cx.notify();
    }

    fn received(&mut self, reply: Reply, cx: &mut Context<Self>) {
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
            });
            cx.notify();
            return;
        }
        if reply.ok {
            if action == "save" {
                cx.quit();
                return;
            }
            if action == "apply" {
                let Some(settings) = reply.settings.filter(Settings::validate) else {
                    self.notice = Some(("无法读取新配置，请重新打开设置。".into(), true));
                    cx.notify();
                    return;
                };
                self.inputs.clear();
                self.prompt = None;
                self.smart_prompt = None;
                self.preview.clear();
                self.saved = settings.clone();
                self.draft = settings;
            }
            let mut patch = reply.patch;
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
            if let Some(text) = patch.prompt_preview.filter(|_| {
                matches!(
                    (action, PAGES[self.page].0),
                    ("smart_prompt", "cleanup") | ("preview_prompt", "service")
                )
            }) {
                self.preview = text
            }
        }
        self.notice = (!reply.message.is_empty())
            .then_some((reply.message, !reply.ok && action != "dismiss"));
        cx.notify();
    }

    fn go(&mut self, page: &str) {
        self.preview.clear();
        self.tools.page = None;
        self.page = PAGES.iter().position(|p| p.0 == page).unwrap_or(0);
        self.selecting_device = false;
        self.deleting = false;
    }

    fn button(
        &self,
        id: impl Into<SharedString>,
        cx: &mut Context<Self>,
        click: impl Fn(&mut Self, &mut Context<Self>) + 'static,
    ) -> Stateful<Div> {
        div()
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

    fn sidebar(&self, cx: &mut Context<Self>) -> gpui::AnyElement {
        let logo = div()
            .flex()
            .items_center()
            .justify_center()
            .gap(px(2.))
            .size(px(33.))
            .rounded(px(10.))
            .bg(rgb(ACCENT))
            .children(
                [7., 14., 21., 12., 6.]
                    .map(|h| div().w(px(2.5)).h(px(h)).rounded_full().bg(rgb(WHITE))),
            );
        let mut side = div()
            .id("sidebar")
            .overflow_y_scroll()
            .flex_none()
            .w(px(180.))
            .h_full()
            .flex()
            .flex_col()
            .bg(rgb(0xf3f6fb))
            .border_r_1()
            .border_color(rgb(LINE))
            .p(px(14.))
            .gap(px(5.))
            .child(
                div()
                    .flex()
                    .items_center()
                    .gap(px(10.))
                    .ml(px(10.))
                    .my(px(15.))
                    .child(logo)
                    .child(
                        div()
                            .font_family("Segoe UI")
                            .text_size(px(21.))
                            .font_weight(FontWeight::BOLD)
                            .child("Cetoura"),
                    ),
            );
        for (i, (id, label, glyph)) in PAGES.into_iter().enumerate() {
            if id == "debug" {
                side = side
                    .child(div().flex_1().min_h(px(16.)))
                    .child(divider().flex_none().mb(px(8.)));
            }
            let selected = self.page == i;
            side = side.child(
                self.button(id, cx, move |editor, _| editor.go(id))
                    .h(px(40.))
                    .justify_start()
                    .pl(px(15.))
                    .gap(px(13.))
                    .when(selected, |s| {
                        s.bg(rgb(TINT))
                            .text_color(rgb(ACCENT))
                            .font_weight(FontWeight::SEMIBOLD)
                    })
                    .when(!selected, |s| s.hover(|s| s.bg(rgb(0xe9eef6))))
                    .child(icon(glyph))
                    .child(label),
            );
        }
        side.into_any_element()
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
        if self.tools.page.is_some() {
            return bar.child(
                self.button("back", cx, |s, _| s.back())
                    .h(px(36.))
                    .px(px(16.))
                    .border_color(rgb(LINE))
                    .hover(|el| el.bg(rgb(TINT)))
                    .child("返回设置"),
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

impl Render for Editor {
    fn render(&mut self, window: &mut Window, cx: &mut Context<Self>) -> impl IntoElement {
        if self.probe.as_ref().is_some_and(|p| p.draft != self.draft) {
            self.stop_probe();
        }
        let (page, title, _) = PAGES[self.page];
        let (page, title) = self.tools.page.unwrap_or((page, title));
        let contents = match page {
            "manage_words" => self.word_page(window, cx),
            "review" => self.review_page(window, cx),
            "about" => self.about_page(cx),
            "dictate" => self.dictate(window, cx),
            "asr" => self.recognize(window, cx),
            "cleanup" => self.cleanup(window, cx),
            "overlay" => self.overlay(window, cx),
            "engine" => self.engine(window, cx),
            "service" => self.service(window, cx),
            "debug" => self.debug(window, cx),
            _ => self.privacy(window, cx),
        };
        let root = div()
            .size_full()
            .flex()
            .bg(rgb(WHITE))
            .text_color(rgb(INK))
            .font_family("Microsoft YaHei UI")
            .text_size(px(15.))
            .line_height(px(23.))
            .track_focus(&self.focus)
            .on_key_down(cx.listener(|this, event: &KeyDownEvent, window, cx| {
                let stroke = &event.keystroke;
                match stroke.key.as_str() {
                    "escape" if this.tools.question.is_some() => {
                        this.answer("dismiss");
                        cx.notify();
                    }
                    _ if this.tools.question.is_some() => return,
                    "escape" if this.tools.page.is_some() && this.pending.is_none() => {
                        this.back();
                        cx.notify();
                    }
                    "tab" if stroke.modifiers.shift => window.focus_prev(cx),
                    "tab" => window.focus_next(cx),
                    "escape" if this.probe.is_some() => {
                        this.stop_probe();
                        cx.notify();
                    }
                    "escape" if this.pending.is_none() => cx.quit(),
                    "s" if stroke.modifiers.control && this.tools.page.is_none() => {
                        this.request("save", cx);
                        cx.notify();
                    }
                    _ => return,
                }
                cx.stop_propagation();
            }));
        if let Some(q) = &self.tools.question {
            return root.child(self.confirmation(q, cx));
        }
        root.child(self.sidebar(cx)).child(
            div()
                .flex_1()
                .min_w_0()
                .flex()
                .flex_col()
                .h_full()
                .child(
                    div()
                        .flex_none()
                        .flex()
                        .items_center()
                        .justify_between()
                        .px(px(28.))
                        .h(px(78.))
                        .child(
                            div()
                                .text_size(px(25.))
                                .line_height(px(36.))
                                .font_weight(FontWeight::BOLD)
                                .child(title),
                        ),
                )
                .child(
                    div()
                        .flex_1()
                        .min_h_0()
                        .px(px(28.))
                        .pb(px(20.))
                        .child(contents)
                        .overflow_y_scrollbar()
                        .id(SharedString::from(format!("page-{page}"))),
                )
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
            Theme::change(ThemeMode::Light, None, cx);
            let options = WindowOptions {
                window_bounds: Some(WindowBounds::centered(None, size(px(894.), px(660.)), cx)),
                window_min_size: Some(size(px(746.), px(462.))),
                titlebar: Some(TitlebarOptions {
                    title: Some("Cetoura 设置".into()),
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
                        saved: settings.clone(),
                        draft: settings.clone(),
                        page: PAGES
                            .iter()
                            .position(|p| p.0 == settings.initial_page)
                            .unwrap_or(0),
                        selecting_device: false,
                        deleting: false,
                        inputs: HashMap::new(),
                        prompt: None,
                        smart_prompt: None,
                        advanced: false,
                        preview: String::new(),
                        pending: None,
                        probe: None,
                        next_probe_id: 0,
                        notice: None,
                        focus,
                    };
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
