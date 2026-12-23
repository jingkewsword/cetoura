use gpui::{DisplayId, Window};
use raw_window_handle::{HasWindowHandle, RawWindowHandle};
use windows_sys::Win32::{
    Foundation::{HWND, LPARAM, LRESULT, RECT, WPARAM},
    Graphics::{Dwm::*, Gdi::*},
    UI::{
        HiDpi::{GetDpiForMonitor, MDT_EFFECTIVE_DPI},
        Input::KeyboardAndMouse::{EnableWindow, IsWindowEnabled},
        Shell::*,
        WindowsAndMessaging::*,
    },
};

// gpui-pre 0.3.16 returns MA_ACTIVATE even for a WS_EX_NOACTIVATE window.
// Preserve mouse events for the buttons while leaving keyboard focus alone.
unsafe extern "system" fn no_activate(
    hwnd: HWND,
    msg: u32,
    wp: WPARAM,
    lp: LPARAM,
    id: usize,
    _: usize,
) -> LRESULT {
    if msg == WM_NCHITTEST && unsafe { IsWindowEnabled(hwnd) } == 0 {
        return HTTRANSPARENT as LRESULT;
    }
    if msg == WM_MOUSEACTIVATE {
        return MA_NOACTIVATE as LRESULT;
    }
    unsafe {
        if msg == WM_NCDESTROY {
            RemoveWindowSubclass(hwnd, Some(no_activate), id);
        }
        DefSubclassProc(hwnd, msg, wp, lp)
    }
}

pub struct Placement {
    pub display: DisplayId,
    rect: RECT,
    scale: f32,
}

impl Placement {
    pub fn foreground() -> Self {
        unsafe {
            let monitor = MonitorFromWindow(GetForegroundWindow(), MONITOR_DEFAULTTOPRIMARY);
            let mut info = MONITORINFO {
                cbSize: size_of::<MONITORINFO>() as u32,
                ..Default::default()
            };
            assert_ne!(GetMonitorInfoW(monitor, &mut info), 0);
            let (mut x, mut y) = (0, 0);
            assert_eq!(
                GetDpiForMonitor(monitor, MDT_EFFECTIVE_DPI, &mut x, &mut y),
                0
            );
            let scale = x as f32 / 96.;
            Self {
                // The Windows backend uses HMONITOR as its GPUI display ID.
                display: DisplayId::new(monitor as u64),
                rect: position(info.rcWork, scale),
                scale,
            }
        }
    }

    pub fn attach(&self, window: &Window) -> Surface {
        let RawWindowHandle::Win32(handle) =
            HasWindowHandle::window_handle(window).unwrap().as_raw()
        else {
            unreachable!()
        };
        let hwnd = handle.hwnd.get() as HWND;
        let r = self.rect;
        unsafe {
            let style = GetWindowLongPtrW(hwnd, GWL_EXSTYLE) as u32;
            SetWindowLongPtrW(hwnd, GWL_EXSTYLE, (style | WS_EX_NOACTIVATE) as isize);
            assert_ne!(SetWindowSubclass(hwnd, Some(no_activate), 1, 0), 0);
            // DirectComposition draws the shadow and alpha. Suppress the native frame.
            let policy = DWMNCRP_DISABLED;
            DwmSetWindowAttribute(
                hwnd,
                DWMWA_NCRENDERING_POLICY as u32,
                (&raw const policy).cast(),
                size_of_val(&policy) as u32,
            );
        }
        Surface {
            hwnd,
            scale: self.scale,
            rect: r,
            inset: -1,
        }
    }
}

fn position(area: RECT, scale: f32) -> RECT {
    let px = |n: f32| (n * scale).round() as i32;
    let width = px(600.).min(area.right - area.left);
    let height = px(82.);
    let left = area.left + (area.right - area.left - width) / 2;
    let top = area.top.max(area.bottom - height - px(56.));
    RECT {
        left,
        top,
        right: left + width,
        bottom: top + height,
    }
}

#[derive(Clone, Copy)]
pub struct Surface {
    hwnd: HWND,
    scale: f32,
    rect: RECT,
    inset: i32,
}

impl Surface {
    pub fn follow_foreground(&mut self) {
        let placement = Placement::foreground();
        self.scale = placement.scale;
        self.rect = placement.rect;
        self.inset = -1;
        self.show();
    }

    pub fn max_width(&self) -> f32 {
        ((self.rect.right - self.rect.left) as f32 / self.scale - 28.).max(148.)
    }

    // Disable hit testing across processes, including the final fade frames.
    pub fn interactive(&self, enabled: bool) {
        unsafe {
            if (IsWindowEnabled(self.hwnd) != 0) != enabled {
                // A disabled top-level HWND can still intercept hits meant for
                // another process. Layered + transparent skips the entire surface.
                let style = GetWindowLongPtrW(self.hwnd, GWL_EXSTYLE) as u32;
                let pass = WS_EX_LAYERED | WS_EX_TRANSPARENT;
                let next = if enabled { style & !pass } else { style | pass };
                SetWindowLongPtrW(self.hwnd, GWL_EXSTYLE, next as isize);
                EnableWindow(self.hwnd, enabled.into());
            }
        }
    }

    pub fn show(&self) {
        let r = self.rect;
        // Move while hidden first. GPUI handles WM_DPICHANGED synchronously
        // and may rescale the size once on a mixed-DPI desktop.
        for flags in [SWP_FRAMECHANGED, SWP_SHOWWINDOW] {
            unsafe {
                assert_ne!(
                    SetWindowPos(
                        self.hwnd,
                        HWND_TOPMOST,
                        r.left,
                        r.top,
                        r.right - r.left,
                        r.bottom - r.top,
                        SWP_NOACTIVATE | flags,
                    ),
                    0
                );
            }
        }
    }

    // Keep the swap chain at a fixed size. Exclude unused sides from mouse input.
    pub fn clip(&mut self, width: f32) {
        let w = self.rect.right - self.rect.left;
        let h = self.rect.bottom - self.rect.top;
        let inset = ((w - (width * self.scale).round() as i32) / 2 - h / 6).max(0);
        if self.inset != inset {
            unsafe {
                let region = CreateRoundRectRgn(inset, 0, w - inset + 1, h + 1, h, h);
                assert!(!region.is_null());
                // On success the system owns the region.
                if SetWindowRgn(self.hwnd, region, 0) == 0 {
                    DeleteObject(region);
                    panic!("Cannot set overlay region");
                }
            }
            self.inset = inset;
        }
    }

    pub fn verify(&self, window: &Window) {
        unsafe {
            assert_ne!(GetForegroundWindow(), self.hwnd, "Overlay took focus");
            assert_ne!(IsWindowVisible(self.hwnd), 0);
            let flags = WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_TOPMOST;
            assert_eq!(
                GetWindowLongPtrW(self.hwnd, GWL_EXSTYLE) as u32 & flags,
                flags
            );
            let mut r = RECT::default();
            assert_ne!(GetWindowRect(self.hwnd, &mut r), 0);
            let coords = |r: RECT| [r.left, r.top, r.right, r.bottom];
            assert_eq!(coords(r), coords(self.rect));
            // A visible HWND alone does not prove the pill is on-screen.
            // A stale GPUI viewport can center it outside the client area.
            assert_ne!(GetClientRect(self.hwnd, &mut r), 0);
            let size = window.viewport_size();
            let to_device = |n: gpui::Pixels| (n.as_f32() * window.scale_factor()).round() as i32;
            assert_eq!(
                (to_device(size.width), to_device(size.height)),
                (r.right, r.bottom)
            );
        }
    }

    pub fn hide(&self) {
        unsafe {
            ShowWindow(self.hwnd, SW_HIDE);
            assert_eq!(IsWindowVisible(self.hwnd), 0);
        }
    }
}

#[test]
fn centers_on_negative_origin_scaled_work_area() {
    let r = position(
        RECT {
            left: -1920,
            top: -80,
            right: 0,
            bottom: 960,
        },
        1.5,
    );
    assert_eq!((r.left, r.top, r.right, r.bottom), (-1410, 753, -510, 876));
}
