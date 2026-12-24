#![windows_subsystem = "windows"]

mod native;

use gpui::{
    MouseButton, Window, WindowBackgroundAppearance, WindowKind, WindowOptions, div, prelude::*,
    px, rgb,
};
use std::time::{Duration, Instant};

const FONT: &str = "Microsoft YaHei UI";
const FINAL: &str = "明天下午三点，去海边拍日落。";
const SCRIPT: &[(u64, &str)] = &[
    (0, "正在听…"),
    (700, "明天"),
    (1200, "明天下午"),
    (1750, "明天下午三点"),
    (2400, "明天下午三点去"),
    (2850, "明天下午三点去海边"),
    (3500, "明天下午三点去海边拍日落"),
];

#[derive(Clone, Copy, PartialEq, Debug, serde::Deserialize)]
#[serde(rename_all = "snake_case")]
enum Stage {
    Listening,
    Busy,
    Final,
    Confirm,
    Flash,
    Receipt,
    Recovery,
    Copied,
    Keys,
    ReviewFailure,
    ReviewKeys,
    AudioRetry,
    CopyOnly,
    PasteOnly,
}

fn event(ms: u64) -> (Stage, &'static str) {
    match ms {
        0..4200 => (
            Stage::Listening,
            SCRIPT.iter().rev().find(|(at, _)| *at <= ms).unwrap().1,
        ),
        4200..5150 => (Stage::Busy, "识别中…"),
        _ => (Stage::Final, FINAL),
    }
}

#[derive(serde::Deserialize)]
#[serde(tag = "op", rename_all = "snake_case")]
enum Command {
    Show {
        id: u64,
        stage: Stage,
        text: String,
        start: bool,
    },
    Level {
        level: f32,
    },
    Hide {
        ms: u64,
    },
}

fn read_commands() -> async_channel::Receiver<Command> {
    use std::io::{self, BufRead};
    let (tx, rx) = async_channel::bounded(64);
    std::thread::spawn(move || {
        for line in io::stdin().lock().lines().map_while(Result::ok) {
            let Ok(command) = serde_json::from_str(&line) else {
                break;
            };
            if tx.send_blocking(command).is_err() {
                return;
            }
        }
    });
    rx
}

struct Pill {
    surface: native::Surface,
    start: Instant,
    last: f32,
    width: f32,
    target: f32,
    opacity: f32,
    stage: Stage,
    text: String,
    level: f32,
    verify: bool,
    rendered: u16,
    id: Option<u64>,
    hide: Option<Instant>,
    input_level: f32,
    scroll: f32,
    destination: f32,
}

fn smooth(old: f32, target: f32, dt: f32) -> f32 {
    let value = target + (old - target) * (-dt / 0.052).exp();
    if (target - value).abs() < 0.1 {
        target
    } else {
        value
    }
}

impl Pill {
    fn new(surface: native::Surface, verify: bool) -> Self {
        Self {
            surface,
            start: Instant::now(),
            last: 0.,
            width: 148.,
            target: 176.,
            opacity: 0.,
            stage: Stage::Listening,
            text: String::new(),
            level: 0.,
            verify,
            rendered: 0,
            id: None,
            hide: None,
            input_level: 0.,
            scroll: 0.,
            destination: 0.,
        }
    }

    fn label(&mut self, stage: Stage, text: String, window: &Window) {
        let mut style = window.text_style();
        style.font_family = FONT.into();
        let line = window.text_system().shape_line(
            text.clone().into(),
            px(17.),
            &[style.to_run(text.len())],
            None,
        );
        let controls = if stage == Stage::AudioRetry {
            180.
        } else if matches!(stage, Stage::ReviewFailure | Stage::ReviewKeys) {
            260.
        } else if stage == Stage::CopyOnly {
            186.
        } else if stage == Stage::PasteOnly {
            248.
        } else if matches!(stage, Stage::Copied | Stage::Recovery) {
            328.
        } else if stage == Stage::Keys {
            168.
        } else if stage == Stage::Listening {
            138.
        } else {
            106.
        };
        let full = line.width.as_f32().ceil() + controls;
        // Keep the three recovery actions under the pointer as feedback changes.
        self.target = if matches!(stage, Stage::Copied | Stage::Recovery) {
            self.surface.max_width()
        } else {
            full.max(176.).min(self.surface.max_width())
        };
        self.destination = (full - self.target).max(0.);
        if stage != self.stage || !text.starts_with(&self.text) {
            // Revisions and a sliding tail replace text at its current pixel position.
            // Retain shared characters when the sender drops an old prefix.
            let overlap = self
                .text
                .char_indices()
                .skip(1)
                .find(|(i, _)| text.starts_with(&self.text[*i..]));
            if let Some((i, _)) = overlap.filter(|_| stage == self.stage && self.scroll > 0.) {
                let removed = window.text_system().shape_line(
                    self.text[..i].to_string().into(),
                    px(17.),
                    &[style.to_run(i)],
                    None,
                );
                self.scroll = (self.scroll - removed.width.as_f32()).max(0.);
            } else {
                self.scroll = self.destination;
            }
        }
        self.stage = stage;
        self.text = text;
        if self.verify {
            println!(
                "{stage:?} width={} viewport={:?} scale={}",
                self.target,
                window.viewport_size(),
                window.scale_factor()
            );
        }
    }

    fn tick(&mut self, window: &Window, cx: &mut Context<Self>) -> bool {
        let elapsed = self.start.elapsed();
        let t = elapsed.as_secs_f32();
        let dt = (t - self.last).clamp(0., 0.05);
        self.last = t;
        if self.verify {
            self.surface.verify(window);
        }
        if self.id.is_none() {
            let (stage, text) = event(elapsed.as_millis() as u64);
            if self.text != text {
                self.label(stage, text.to_owned(), window);
            }
            self.input_level =
                (0.55 + 0.32 * (t * 7.).sin() + 0.13 * (t * 21.).sin()).clamp(0., 1.);
            self.hide = Some(self.start + Duration::from_millis(7400));
        }
        let remaining = self
            .hide
            .map(|d| d.saturating_duration_since(Instant::now()).as_secs_f32())
            .unwrap_or(f32::INFINITY);
        if remaining <= 0. {
            if self.verify {
                assert_eq!(self.rendered, 0b111, "Missing render stage");
            }
            return false;
        }
        self.level = smooth(self.level, self.input_level, dt);
        self.opacity = (t / 0.13).min(remaining / 0.08).clamp(0., 1.);
        self.width = smooth(self.width, self.target, dt);
        self.scroll = smooth(self.scroll, self.destination, dt);
        self.surface
            .interactive(self.stage != Stage::Receipt && remaining > 0.08);
        self.surface.clip(self.width);
        cx.notify();
        true
    }
}

async fn run_live(
    this: gpui::WeakEntity<Pill>,
    cx: &mut gpui::AsyncWindowContext,
    mut surface: native::Surface,
    rx: async_channel::Receiver<Command>,
) {
    let mut visible = false;
    let mut latest = None;
    println!("ready");
    loop {
        let first = if visible {
            cx.background_executor()
                .timer(Duration::from_millis(15))
                .await;
            None
        } else {
            let Ok(command) = rx.recv().await else { break };
            Some(command)
        };
        if rx.is_closed() && rx.is_empty() && first.is_none() {
            break;
        }
        for command in first
            .into_iter()
            .chain(std::iter::from_fn(|| rx.try_recv().ok()))
        {
            match command {
                Command::Show {
                    id,
                    stage,
                    text,
                    start,
                } => {
                    if latest.is_some_and(|last| id < last || (id == last && (!visible || start))) {
                        continue;
                    }
                    latest = Some(id);
                    let reset = start || !visible;
                    if reset {
                        surface.follow_foreground();
                        visible = true;
                    }
                    if this
                        .update_in(cx, |pill, window, _| {
                            if reset {
                                *pill = Pill::new(surface, false);
                            }
                            pill.id = Some(id);
                            pill.hide = None;
                            pill.label(stage, text, window);
                        })
                        .is_err()
                    {
                        return;
                    }
                }
                Command::Level { level } => {
                    let _ = this.update(cx, |pill, _| pill.input_level = level.clamp(0., 1.));
                }
                Command::Hide { ms } => {
                    let _ = this.update(cx, |pill, _| {
                        pill.hide = Some(Instant::now() + Duration::from_millis(ms.min(60000)));
                    });
                }
            }
        }
        if visible
            && !matches!(
                this.update_in(cx, |pill, window, cx| pill.tick(window, cx)),
                Ok(true)
            )
        {
            surface.hide();
            visible = false;
        }
    }
    let _ = this.update(cx, |_, cx| cx.quit());
}

fn button(confirm: bool, active: bool, id: Option<u64>) -> impl IntoElement {
    div()
        .flex_none()
        .size(px(26.))
        .rounded_full()
        .flex()
        .items_center()
        .justify_center()
        .font_family("Segoe MDL2 Assets")
        .text_size(px(12.))
        .text_color(rgb(if active { 0xffffff } else { 0x9aa0aa }))
        .bg(rgb(if confirm && active {
            0x20b878
        } else {
            0x33333e
        }))
        .when(active, |el| {
            el.cursor_pointer()
                .hover(move |el| el.bg(rgb(if confirm { 0x34d37e } else { 0x49495a })))
                .on_mouse_down(MouseButton::Left, move |_, _, cx| {
                    if let Some(id) = id {
                        let action = if confirm { "confirm" } else { "cancel" };
                        println!("{action} {id}");
                    } else {
                        cx.quit();
                    }
                })
        })
        .child(if confirm { "\u{e73e}" } else { "\u{e711}" })
}

fn action_button(action: &'static str, label: &'static str, id: Option<u64>) -> impl IntoElement {
    div()
        .flex_none()
        .rounded_full()
        .when(action == "copy", |el| {
            el.min_w(px(74.)).flex().justify_center()
        })
        .bg(rgb(if action == "copy" { 0x205cb1 } else { 0x303c50 }))
        .px(px(9.))
        .py(px(5.))
        .font_family(FONT)
        .text_size(px(14.))
        .text_color(rgb(0xcde4ff))
        .cursor_pointer()
        .hover(|el| el.bg(rgb(0x415779)))
        .on_mouse_down(MouseButton::Left, move |_, _, _| {
            if let Some(id) = id {
                println!("{action} {id}");
            }
        })
        .child(label)
}

impl Render for Pill {
    fn render(&mut self, _: &mut Window, _: &mut Context<Self>) -> impl IntoElement {
        if !self.text.is_empty() {
            self.rendered |= 1 << self.stage as u8;
        }
        let recovery = matches!(
            self.stage,
            Stage::Recovery | Stage::Copied | Stage::Keys | Stage::CopyOnly | Stage::PasteOnly
        );
        let review = matches!(self.stage, Stage::ReviewFailure | Stage::ReviewKeys);
        let listening = self.stage == Stage::Listening;
        let dim = self.stage == Stage::Busy || self.text == SCRIPT[0].1;
        let bars = (0..4).map(|i| {
            let wave = 0.6 + 0.4 * (self.last * 12. - i as f32 * 1.35).sin();
            let h = 3. + wave * (4. + 13. * self.level);
            div().w(px(3.5)).h(px(h)).rounded_full().bg(rgb(0x629dff))
        });
        div()
            .size_full()
            .flex()
            .items_center()
            .justify_center()
            .child(
                div()
                    .w(px(self.width))
                    .h(px(54.))
                    .opacity(self.opacity)
                    .bg(rgb(0x1c1c22))
                    .border_1()
                    .border_color(rgb(0x42424e))
                    .rounded_full()
                    .shadow_md()
                    .px(px(15.))
                    .gap(px(10.))
                    .flex()
                    .items_center()
                    .when(self.stage != Stage::Receipt, |el| {
                        el.child(button(false, true, self.id))
                    })
                    .child(
                        div()
                            .flex_1()
                            .min_w_0()
                            .overflow_hidden()
                            .whitespace_nowrap()
                            .font_family(FONT)
                            .text_size(px(17.))
                            .text_color(rgb(if dim { 0xbec3d2 } else { 0xf3f4f7 }))
                            .flex()
                            .items_center()
                            .child(
                                div()
                                    .flex_none()
                                    .ml(px(-self.scroll))
                                    .child(self.text.clone()),
                            ),
                    )
                    .when(listening, |el| {
                        el.child(
                            div()
                                .flex_none()
                                .flex()
                                .w(px(22.))
                                .items_center()
                                .justify_between()
                                .children(bars),
                        )
                    })
                    .when(recovery, |el| {
                        el.when(
                            !matches!(self.stage, Stage::CopyOnly | Stage::PasteOnly),
                            |el| el.child(action_button("keyboard", "逐字输入", self.id)),
                        )
                        .when(self.stage != Stage::Keys, |el| {
                            let label = if self.stage == Stage::Copied {
                                "再次复制"
                            } else {
                                "复制"
                            };
                            el.when(self.stage != Stage::CopyOnly, |el| {
                                el.child(action_button("paste", "尝试粘贴", self.id))
                            })
                            .child(action_button("copy", label, self.id))
                        })
                    })
                    .when(review, |el| {
                        el.child(action_button("review", "重新整理", self.id))
                            .when(self.stage == Stage::ReviewFailure, |el| {
                                el.child(action_button("copy", "复制", self.id))
                            })
                    })
                    .when(self.stage == Stage::AudioRetry, |el| {
                        el.child(action_button("retry_audio", "重试识别", self.id))
                    })
                    .when(
                        !recovery
                            && !review
                            && !matches!(self.stage, Stage::AudioRetry | Stage::Receipt),
                        |el| {
                            el.child(button(
                                true,
                                matches!(
                                    self.stage,
                                    Stage::Final | Stage::Confirm | Stage::Listening
                                ),
                                self.id,
                            ))
                        },
                    ),
            )
    }
}

fn main() {
    let live = std::env::args().any(|s| s == "--live");
    let verify = std::env::args().any(|s| s == "--verify");
    gpui_platform::application().run(move |cx| {
        let placement = native::Placement::foreground();
        let options = WindowOptions {
            display_id: Some(placement.display),
            kind: WindowKind::PopUp,
            titlebar: None,
            is_movable: false,
            is_resizable: false,
            is_minimizable: false,
            show: false,
            focus: false,
            window_background: WindowBackgroundAppearance::Transparent,
            inactive_frame_interval: None,
            ..Default::default()
        };
        let opening = cx.open_window(options, move |window, cx| {
            let surface = placement.attach(window);
            cx.new(|cx| {
                cx.spawn_in(window, async move |this, cx| {
                    // Resize after GPUI has registered this window and released
                    // its mutable App borrow, so WM_SIZE reaches the viewport.
                    if this.upgrade().is_none() {
                        return;
                    }
                    if live {
                        run_live(this, cx, surface, read_commands()).await;
                        return;
                    }
                    surface.show();
                    loop {
                        cx.background_executor()
                            .timer(Duration::from_millis(16))
                            .await;
                        if !matches!(
                            this.update_in(cx, |pill: &mut Pill, window, cx| pill.tick(window, cx)),
                            Ok(true)
                        ) {
                            surface.hide();
                            if verify {
                                println!("Hidden");
                            }
                            let _ = this.update(cx, |_, cx| cx.quit());
                            break;
                        }
                    }
                })
                .detach();
                Pill::new(surface, verify)
            })
        });
        cx.spawn(async move |_| {
            opening.await.expect("Cannot open GPUI overlay");
        })
        .detach();
        cx.on_window_closed(|cx, _| cx.quit()).detach();
    });
}

#[test]
fn script_grows_then_replaces_preview_with_final() {
    for pair in SCRIPT[1..].windows(2) {
        assert!(pair[1].1.starts_with(pair[0].1));
        assert_eq!(event(pair[1].0), (Stage::Listening, pair[1].1));
    }
    assert_eq!(event(4199).0, Stage::Listening);
    assert_eq!(event(4200).0, Stage::Busy);
    assert_eq!(event(5150), (Stage::Final, FINAL));
}

#[test]
fn live_commands_have_separate_preview_and_confirmation_states() {
    let json = r#"{"op":"show","id":12,"stage":"confirm","text":"听写内容","start":false}"#;
    let command = serde_json::from_str::<Command>(json).unwrap();
    assert!(matches!(
        command,
        Command::Show {
            id: 12,
            stage: Stage::Confirm,
            start: false,
            ..
        }
    ));
    assert!(serde_json::from_str::<Command>(r#"{"op":"hide","ms":-1}"#).is_err());
}

#[test]
fn scroll_tracks_elapsed_time_and_settles_at_the_end() {
    let step = smooth(0., 45., 0.016);
    assert!(step > 0. && step < 45.);
    assert!((smooth(step, 45., 0.016) - smooth(0., 45., 0.032)).abs() < 0.001);
    assert_eq!(smooth(44.95, 45., 0.016), 45.);
}
