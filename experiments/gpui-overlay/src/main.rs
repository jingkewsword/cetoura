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

#[derive(Clone, Copy, PartialEq, Debug)]
enum Stage {
    Listening,
    Busy,
    Final,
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

struct Pill {
    surface: native::Surface,
    start: Instant,
    last: f32,
    width: f32,
    target: f32,
    opacity: f32,
    stage: Stage,
    text: &'static str,
    level: f32,
    verify: bool,
    rendered: u8,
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
            text: "",
            level: 0.,
            verify,
            rendered: 0,
        }
    }

    fn tick(&mut self, window: &Window, cx: &mut Context<Self>) -> bool {
        let elapsed = self.start.elapsed();
        let t = elapsed.as_secs_f32();
        let dt = (t - self.last).min(0.05);
        self.last = t;
        if self.verify {
            self.surface.verify(window);
        }
        if t >= 7.4 {
            self.surface.hide();
            if self.verify {
                assert_eq!(self.rendered, 0b111, "Missing render stage");
                println!("Hidden");
            }
            cx.quit();
            return false;
        }
        let (stage, text) = event(elapsed.as_millis() as u64);
        if self.text != text {
            self.text = text;
            self.stage = stage;
            let mut style = window.text_style();
            style.font_family = FONT.into();
            let line = window.text_system().shape_line(
                text.into(),
                px(17.),
                &[style.to_run(text.len())],
                None,
            );
            let controls = if stage == Stage::Listening {
                138.
            } else {
                106.
            };
            self.target = (line.width.as_f32().ceil() + controls).max(176.);
            if self.verify {
                println!(
                    "{stage:?} {text} width={} viewport={:?} scale={}",
                    self.target,
                    window.viewport_size(),
                    window.scale_factor()
                );
            }
        }
        let level = (0.55 + 0.32 * (t * 7.).sin() + 0.13 * (t * 21.).sin()).clamp(0., 1.);
        self.level += (level - self.level) * (1. - (-dt / 0.065).exp());
        self.opacity = (t / 0.13).min((7.4 - t) / 0.16).clamp(0., 1.);
        let goal = if t >= 7.24 {
            self.target - 28.
        } else {
            self.target
        };
        self.width += (goal - self.width) * (1. - (-dt / 0.052).exp());
        self.surface.clip(self.width);
        cx.notify();
        true
    }
}

fn button(confirm: bool, active: bool) -> impl IntoElement {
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
                .on_mouse_down(MouseButton::Left, |_, _, cx| cx.quit())
        })
        .child(if confirm { "\u{e73e}" } else { "\u{e711}" })
}

impl Render for Pill {
    fn render(&mut self, _: &mut Window, _: &mut Context<Self>) -> impl IntoElement {
        if !self.text.is_empty() {
            self.rendered |= 1 << self.stage as u8;
        }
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
                    .child(button(false, true))
                    .child(
                        div()
                            .flex_1()
                            .min_w_0()
                            .overflow_hidden()
                            .whitespace_nowrap()
                            .font_family(FONT)
                            .text_size(px(17.))
                            .text_color(rgb(if dim { 0xbec3d2 } else { 0xf3f4f7 }))
                            .child(self.text),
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
                    .child(button(true, self.stage == Stage::Final)),
            )
    }
}

fn main() {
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
                    surface.show();
                    loop {
                        cx.background_executor()
                            .timer(Duration::from_millis(16))
                            .await;
                        if !matches!(
                            this.update_in(cx, |pill: &mut Pill, window, cx| pill.tick(window, cx)),
                            Ok(true)
                        ) {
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
