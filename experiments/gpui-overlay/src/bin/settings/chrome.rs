//! Keep the native window frame and non-client hit testing. GPUI's Windows
//! backend handles caption clicks, system commands, snap layouts and resize.
use super::*;
use gpui::{App, WindowControlArea as Area};
use std::{cell::Cell, rc::Rc, time::Instant};
use windows_sys::Win32::UI::WindowsAndMessaging::{
    SPI_GETCLIENTAREAANIMATION, SystemParametersInfoW,
};

pub(super) fn reduce_motion() -> bool {
    let mut animations: i32 = 1;
    // SPI_GETCLIENTAREAANIMATION writes one Win32 BOOL into pvParam.
    unsafe {
        SystemParametersInfoW(
            SPI_GETCLIENTAREAANIMATION,
            0,
            (&raw mut animations).cast(),
            0,
        );
    }
    animations == 0
}

/// Use the native system menu even when Windows doesn't draw the caption.
/// Posting the keyboard menu command avoids a nested menu loop during render.
pub(super) fn caption(el: Div) -> Div {
    use gpui::MouseButton;
    use raw_window_handle::{HasWindowHandle, RawWindowHandle};
    use windows_sys::Win32::UI::WindowsAndMessaging::{PostMessageW, SC_KEYMENU, WM_SYSCOMMAND};
    el.window_control_area(Area::Drag)
        .on_mouse_down(MouseButton::Right, |_, _, cx| cx.stop_propagation())
        .on_mouse_up(MouseButton::Right, |_, window, cx| {
            let Ok(handle) = HasWindowHandle::window_handle(window) else {
                return;
            };
            if let RawWindowHandle::Win32(raw) = handle.as_raw() {
                cx.stop_propagation();
                // SAFETY: Post the Alt+Space system command to this window only.
                unsafe {
                    PostMessageW(raw.hwnd.get() as _, WM_SYSCOMMAND, SC_KEYMENU as _, 32);
                }
            }
        })
}

pub(super) fn title_row(window: &Window, profile: Option<Div>) -> Div {
    let maximized = window.is_maximized();
    let mut row = div()
        .flex_none()
        .flex()
        .w_full()
        .h(px(36.))
        .when_some(profile, |s, profile| {
            s.h(px(52.))
                .border_b_1()
                .border_color(rgb(LINE))
                .child(profile)
        })
        .child(caption(div().flex_1().min_w(px(32.)).h_full()));
    for (area, label, glyph) in [
        (Area::Min, "最小化", "\u{e921}"),
        if maximized {
            (Area::Max, "还原", "\u{e923}")
        } else {
            (Area::Max, "最大化", "\u{e922}")
        },
        (Area::Close, "关闭", "\u{e8bb}"),
    ] {
        row = row.child(
            div()
                .id(label)
                .aria_label(label)
                .flex_none()
                .w(px(46.))
                .h(px(36.))
                .flex()
                .items_center()
                .justify_center()
                .window_control_area(area)
                .hover(move |s| {
                    if area == Area::Close {
                        s.bg(rgb(0xc42b1c)).text_color(rgb(WHITE))
                    } else {
                        s.bg(rgb(0xe9edf3))
                    }
                })
                .child(icon(glyph).text_size(px(11.))),
        );
    }
    row
}

pub(super) struct Branding {
    pub visible: Rc<Cell<bool>>,
    from: f32,
    target: f32,
    started: Instant,
}

impl Branding {
    pub fn new(about: bool) -> Self {
        let opacity = if about { 0. } else { 1. };
        Self {
            visible: Rc::new(Cell::new(about)),
            from: opacity,
            target: opacity,
            started: Instant::now(),
        }
    }

    fn sample(&self) -> f32 {
        let t = (self.started.elapsed().as_secs_f32() / 0.16).min(1.);
        self.from + (self.target - self.from) * t * t * (3. - 2. * t)
    }

    pub fn sidebar_header(&mut self, window: &Window, cx: &App, compact: bool) -> Div {
        let target = if self.visible.get() { 0. } else { 1. };
        if target != self.target {
            self.from = self.sample();
            self.target = target;
            self.started = Instant::now();
        }
        let opacity = if cx.reduce_motion() {
            target
        } else {
            self.sample().clamp(0., 1.)
        };
        if (target - opacity).abs() > 0.001 {
            window.request_animation_frame();
        }
        // Both states occupy the exact same box, including during a reversal.
        caption(
            div()
                .relative()
                .flex_none()
                .h(px(34.))
                .ml(px(10.))
                .mt(px(4.))
                .mb(px(if compact { 8. } else { 18. })),
        )
        .child(
            div()
                .size_full()
                .flex()
                .items_center()
                .gap(px(10.))
                .opacity(opacity)
                .child(about::logo(34., window))
                .child(
                    div()
                        .font_family("Segoe UI")
                        .text_size(px(21.))
                        .font_weight(FontWeight::BOLD)
                        .child("Cetoura"),
                ),
        )
        .child(
            div()
                .absolute()
                .inset_0()
                .flex()
                .items_center()
                .opacity((1. - 1.6 * opacity).max(0.))
                .text_size(px(20.))
                .font_weight(FontWeight::BOLD)
                .child("设置"),
        )
    }
}

// GPUI registers one icon per window class at the system DPI. Give just this
// settings window correctly sized icons when it moves between displays.
#[derive(Default)]
pub(super) struct WindowIcons {
    hwnd: isize,
    scale: f32,
    owned: [isize; 2],
}

impl WindowIcons {
    pub fn visible(&self) -> bool {
        use windows_sys::Win32::UI::WindowsAndMessaging::{IsIconic, IsWindowVisible};
        self.hwnd != 0
            && unsafe { IsWindowVisible(self.hwnd as _) != 0 && IsIconic(self.hwnd as _) == 0 }
    }
    pub fn update(&mut self, window: &Window) {
        use raw_window_handle::{HasWindowHandle, RawWindowHandle};
        use windows_sys::Win32::UI::WindowsAndMessaging::{
            DestroyIcon, GWLP_HINSTANCE, GetWindowLongPtrW, ICON_BIG, ICON_SMALL, IMAGE_ICON,
            LoadImageW, SendMessageW, WM_SETICON,
        };
        let scale = window.scale_factor();
        if self.scale == scale {
            return;
        }
        let Ok(handle) = HasWindowHandle::window_handle(window) else {
            return;
        };
        let RawWindowHandle::Win32(raw) = handle.as_raw() else {
            return;
        };
        self.hwnd = raw.hwnd.get();
        let hwnd = self.hwnd as _;
        self.scale = scale;
        // SAFETY: HWND belongs to the live window on this thread. LoadImage
        // without LR_SHARED gives ownership to us. Never destroy class icons.
        unsafe {
            let module = GetWindowLongPtrW(hwnd, GWLP_HINSTANCE) as _;
            for (i, (slot, dip)) in [(ICON_SMALL, 16.), (ICON_BIG, 32.)].into_iter().enumerate() {
                let size = (dip * scale).round() as i32;
                let icon = LoadImageW(module, 1 as _, IMAGE_ICON, size, size, 0);
                if !icon.is_null() {
                    SendMessageW(hwnd, WM_SETICON, slot as _, icon as _);
                    let old = std::mem::replace(&mut self.owned[i], icon as _);
                    if old != 0 {
                        DestroyIcon(old as _);
                    }
                }
            }
        }
    }
}

impl Drop for WindowIcons {
    fn drop(&mut self) {
        for &icon in &self.owned {
            if icon != 0 {
                // SAFETY: Only non-shared handles loaded by update are stored.
                unsafe {
                    windows_sys::Win32::UI::WindowsAndMessaging::DestroyIcon(icon as _);
                }
            }
        }
    }
}
