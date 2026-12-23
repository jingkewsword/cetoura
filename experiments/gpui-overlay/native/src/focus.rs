//! Borrow the focused element for this MTA call only. Do not read CurrentValue.
use windows::{
    core::Interface,
    Win32::{
        System::{Com::SAFEARRAY, Ole::*},
        UI::Accessibility::{IUIAutomationElement, IUIAutomationValuePattern, UIA_ValuePatternId},
    },
};

struct RuntimeId(*mut SAFEARRAY);
impl Drop for RuntimeId {
    fn drop(&mut self) {
        unsafe {
            let _ = SafeArrayDestroy(self.0);
        }
    }
}

unsafe fn facts(
    element: &IUIAutomationElement,
    ids: &mut [i32],
    writable: &mut bool,
) -> Option<i32> {
    if let Ok(value) = element.GetCurrentPatternAs::<IUIAutomationValuePattern>(UIA_ValuePatternId)
    {
        if value.CurrentIsReadOnly().ok()?.as_bool() {
            return Some(-1);
        }
        *writable = true;
    }
    let raw = element.GetRuntimeId().ok()?;
    if raw.is_null() {
        return None;
    }
    let array = RuntimeId(raw);
    if SafeArrayGetDim(array.0) != 1 || SafeArrayGetElemsize(array.0) != 4 {
        return None;
    }
    let lo = SafeArrayGetLBound(array.0, 1).ok()?;
    let hi = SafeArrayGetUBound(array.0, 1).ok()?;
    let n = hi.checked_sub(lo)?.checked_add(1)?;
    if n <= 0 || n as usize > ids.len() {
        return None;
    }
    for (index, slot) in (lo..=hi).zip(ids) {
        SafeArrayGetElement(array.0, &index, (slot as *mut i32).cast()).ok()?;
    }
    Some(n)
}

#[no_mangle]
pub unsafe extern "C" fn editor_identity(
    element: *mut std::ffi::c_void,
    ids: *mut i32,
    writable: *mut bool,
) -> i32 {
    let Some(el) = IUIAutomationElement::from_raw_borrowed(&element) else {
        return 0;
    };
    *writable = false;
    facts(el, std::slice::from_raw_parts_mut(ids, 64), &mut *writable).unwrap_or(0)
}
