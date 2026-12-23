//! Narrow Win32 boundary. The controller retains user consent, UIA and retry policy.
use std::{mem::size_of, ptr, slice};
use windows_sys::Win32::{
    Foundation::*,
    System::{DataExchange::*, Memory::*},
    UI::{Input::KeyboardAndMouse::*, WindowsAndMessaging::*},
};

#[no_mangle]
pub unsafe extern "C" fn current_target(out: *mut usize) -> bool {
    let main = GetForegroundWindow();
    if main.is_null() {
        return false;
    }
    let mut pid = 0;
    let tid = GetWindowThreadProcessId(main, &mut pid);
    let mut info = GUITHREADINFO {
        cbSize: size_of::<GUITHREADINFO>() as _,
        ..Default::default()
    };
    if tid == 0
        || pid == 0
        || GetGUIThreadInfo(tid, &mut info) == 0
        || info.hwndActive != main
        || info.hwndFocus.is_null()
        || GetForegroundWindow() != main
    {
        return false;
    }
    ptr::copy_nonoverlapping(
        [
            main as usize,
            info.hwndFocus as usize,
            tid as usize,
            pid as usize,
        ]
        .as_ptr(),
        out,
        4,
    );
    true
}

#[no_mangle]
pub unsafe extern "C" fn edit_message(
    hwnd: HWND,
    msg: u32,
    w: usize,
    l: isize,
    result: *mut usize,
) -> bool {
    matches!(msg, 0xe | 0xb0 | 0xc2 | 0x302 | 0xd2 | 0xd5 | 0)
        && SendMessageTimeoutW(
            hwnd,
            msg,
            w,
            l,
            SMTO_ABORTIFHUNG | SMTO_ERRORONEXIT,
            60,
            result,
        ) != 0
}
fn event(key: u16, unit: u16, flags: u32) -> INPUT {
    INPUT {
        r#type: INPUT_KEYBOARD,
        Anonymous: INPUT_0 {
            ki: KEYBDINPUT {
                wVk: key,
                wScan: unit,
                dwFlags: flags,
                ..Default::default()
            },
        },
    }
}
fn keys(text: &[u16]) -> Vec<INPUT> {
    if text.iter().any(|&v| v < 32) {
        return vec![];
    }
    text.iter()
        .flat_map(|&unit| {
            [
                event(0, unit, KEYEVENTF_UNICODE),
                event(0, unit, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP),
            ]
        })
        .collect()
}
fn chord(mut send: impl FnMut(&[INPUT]) -> u32) -> u32 {
    let events = [
        event(17, 0, 0),
        event(86, 0, 0),
        event(86, 0, KEYEVENTF_KEYUP),
        event(17, 0, KEYEVENTF_KEYUP),
    ];
    let sent = send(&events);
    if sent == 2 {
        send(&events[2..3]);
    }
    if (1..4).contains(&sent) {
        send(&events[3..]);
    }
    sent
}
#[no_mangle]
pub unsafe extern "C" fn emit(text: *const u16, len: u32) -> u32 {
    let send = |ev: &[INPUT]| SendInput(ev.len() as _, ev.as_ptr(), size_of::<INPUT>() as _);
    if text.is_null() {
        return chord(send);
    }
    let ev = keys(slice::from_raw_parts(text, len as usize));
    if ev.is_empty() {
        return 0;
    }
    send(&ev)
}

#[no_mangle]
pub unsafe extern "C" fn clip_open(hwnd: HWND) -> i32 {
    let initial = GetClipboardSequenceNumber();
    for ms in [0, 15, 35, 70, 120] {
        if ms > 0 {
            std::thread::sleep(std::time::Duration::from_millis(ms));
        }
        if OpenClipboard(hwnd) != 0 {
            if (ms != 0 && initial == 0) || GetClipboardSequenceNumber() != initial {
                CloseClipboard();
                return -1;
            }
            return 1;
        }
    }
    0
}

#[repr(C)]
pub struct Item {
    format: u32,
    data: *const u8,
    size: usize,
}
struct Block(HGLOBAL);
impl Drop for Block {
    fn drop(&mut self) {
        unsafe {
            GlobalFree(self.0);
        }
    }
}
unsafe fn allocate(bytes: &[u8]) -> Option<Block> {
    let h = GlobalAlloc(GMEM_MOVEABLE | GMEM_ZEROINIT, bytes.len());
    if h.is_null() {
        return None;
    }
    let block = Block(h);
    let p = GlobalLock(h);
    if p.is_null() {
        return None;
    }
    ptr::copy_nonoverlapping(bytes.as_ptr(), p.cast(), bytes.len());
    GlobalUnlock(h);
    Some(block)
}
unsafe fn matches_text(h: HGLOBAL, text: &[u8]) -> bool {
    if h.is_null() || GlobalSize(h) < text.len() {
        return false;
    }
    let p = GlobalLock(h);
    if p.is_null() {
        return false;
    }
    let ok = slice::from_raw_parts(p.cast::<u8>(), text.len()) == text;
    GlobalUnlock(h);
    ok
}
// Allocation is complete before EmptyClipboard. Ownership transfers per successful format.
// Only compare our own just-written UTF-16 including the terminator, never allocator padding.
#[no_mangle]
pub unsafe extern "C" fn clip_publish(items: *const Item, n: u32) -> i32 {
    let items = slice::from_raw_parts(items, n as usize);
    let mut blocks = Vec::new();
    for item in items {
        let Some(block) = allocate(slice::from_raw_parts(item.data, item.size)) else {
            return 0;
        };
        blocks.push(block);
    }
    if EmptyClipboard() == 0 {
        return 0;
    }
    for (item, block) in items.iter().zip(blocks) {
        if SetClipboardData(item.format, block.0).is_null() {
            return 0;
        }
        std::mem::forget(block);
    }
    if let Some(text) = items.last() {
        if text.format != 13
            || !matches_text(
                GetClipboardData(13),
                slice::from_raw_parts(text.data, text.size),
            )
        {
            return -1;
        }
    }
    1
}
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn unicode_and_partial() {
        assert_eq!(keys(&"字😀".encode_utf16().collect::<Vec<_>>()).len(), 6);
        assert!(keys(&[65, 13]).is_empty());
        for expected in 0..=4 {
            let mut calls = vec![];
            assert_eq!(
                chord(|e| {
                    calls.push(e.len());
                    expected
                }),
                expected
            );
            assert_eq!(calls.len(), [1, 2, 3, 2, 1][expected as usize]);
            assert_eq!(calls[0], 4);
        }
    }
    #[test]
    fn isolated_global_memory() {
        unsafe {
            let b = allocate(&[65, 0, 0, 0, 7, 7]).unwrap();
            assert!(matches_text(b.0, &[65, 0, 0, 0]));
            assert!(!matches_text(b.0, &[66, 0, 0, 0]));
        }
    }
}
