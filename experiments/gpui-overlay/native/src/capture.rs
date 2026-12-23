//! One append-only take. PortAudio owns the only writer; the reader may only
//! copy an already published prefix. No Python, allocation or waits in the callback.
use std::{
    cell::UnsafeCell,
    mem::MaybeUninit,
    ptr, slice,
    sync::atomic::{AtomicPtr, AtomicU32, Ordering::*},
};
use windows_sys::Win32::{
    Foundation::{CloseHandle, HANDLE},
    System::Threading::{CreateEventW, SetEvent, WaitForSingleObject},
};

#[derive(Default)]
struct Signal {
    energy: f64,
    peak: f32,
}

pub struct Capture {
    storage: Vec<UnsafeCell<MaybeUninit<f32>>>,
    written: AtomicU32,
    failure: AtomicU32,
    // Accessed by the writer only until Pa_StopStream completes.
    signal: UnsafeCell<Signal>,
    event: HANDLE,
}
impl Drop for Capture {
    fn drop(&mut self) {
        unsafe {
            CloseHandle(self.event);
        }
    }
}

#[no_mangle]
pub unsafe extern "C" fn capture_new(capacity: u32) -> *mut Capture {
    if capacity == 0 || capacity > 602 * 16000 {
        return ptr::null_mut();
    }
    let mut storage = Vec::new();
    if storage.try_reserve_exact(capacity as usize).is_err() {
        return ptr::null_mut();
    }
    // Unwritten cells are MaybeUninit. Never expose them to callers.
    storage.set_len(capacity as usize);
    let event = CreateEventW(ptr::null(), 0, 0, ptr::null());
    if event.is_null() {
        return ptr::null_mut();
    }
    Box::into_raw(Box::new(Capture {
        storage,
        written: 0.into(),
        failure: 0.into(),
        signal: UnsafeCell::default(),
        event,
    }))
}

// On driver close failure only an inert pointer-size token survives. A late
// callback cannot access the freed take or a later recording's audio.
#[no_mangle]
pub extern "C" fn capture_register(p: *mut Capture) -> *mut AtomicPtr<Capture> {
    Box::into_raw(Box::new(AtomicPtr::new(p)))
}

#[no_mangle]
pub unsafe extern "C" fn capture_detach(token: *mut AtomicPtr<Capture>, closed: bool) {
    // A null slot means an in-flight writer owns the take until it returns it.
    while (*token).swap(ptr::null_mut(), AcqRel).is_null() {
        std::thread::yield_now();
    }
    if closed {
        drop(Box::from_raw(token));
    }
}

#[no_mangle]
pub unsafe extern "C" fn capture_callback(
    input: *const f32,
    _: *mut u8,
    frames: u32,
    _: *const u8,
    flags: u32,
    token: *mut AtomicPtr<Capture>,
) -> i32 {
    let p = (*token).swap(ptr::null_mut(), AcqRel);
    if p.is_null() {
        return 2;
    }
    let result = append(&*p, input, frames, flags);
    (*token).store(p, Release);
    result
}

unsafe fn append(c: &Capture, input: *const f32, frames: u32, flags: u32) -> i32 {
    if c.failure.load(Acquire) != 0 {
        return 2;
    }
    let start = c.written.load(Relaxed) as usize;
    let error = if flags & 3 != 0 || input.is_null() {
        1
    }
    // paInputUnderflow / paInputOverflow
    else if frames as usize > c.storage.len() - start {
        2
    } else {
        0
    };
    if error != 0 {
        c.failure.store(error, Release);
        SetEvent(c.event);
        return 2; // paAbort. Never treat a truncated prefix as a completed utterance.
    }
    if frames == 0 {
        return 0;
    }
    let block = slice::from_raw_parts(input, frames as usize);
    let signal = &mut *c.signal.get();
    for &x in block {
        if !x.is_finite() {
            c.failure.store(1, Release);
            SetEvent(c.event);
            return 2;
        }
        signal.energy += (x as f64) * (x as f64);
        signal.peak = signal.peak.max(x.abs());
    }
    ptr::copy_nonoverlapping(
        input,
        c.storage.as_ptr().add(start).cast_mut().cast(),
        block.len(),
    );
    c.written.store(start as u32 + frames, Release);
    SetEvent(c.event);
    0
}

#[no_mangle]
pub unsafe extern "C" fn capture_len(p: *const Capture) -> u32 {
    (*p).written.load(Acquire)
}
#[no_mangle]
pub unsafe extern "C" fn capture_failed(p: *const Capture) -> u32 {
    (*p).failure.load(Acquire)
}
#[no_mangle]
pub unsafe extern "C" fn capture_wait(p: *const Capture) {
    WaitForSingleObject((*p).event, 100);
}
#[no_mangle]
pub unsafe extern "C" fn capture_wake(p: *const Capture) {
    SetEvent((*p).event);
}
#[no_mangle]
pub unsafe extern "C" fn capture_copy(
    p: *const Capture,
    offset: u32,
    count: u32,
    out: *mut f32,
) -> bool {
    if offset
        .checked_add(count)
        .is_none_or(|end| end > capture_len(p))
    {
        return false;
    }
    ptr::copy_nonoverlapping(
        (*p).storage.as_ptr().add(offset as usize).cast(),
        out,
        count as usize,
    );
    true
}
#[no_mangle]
pub unsafe extern "C" fn capture_level(p: *const Capture) -> f32 {
    let n = capture_len(p) as usize;
    if n == 0 {
        return 0.;
    }
    let start = n.saturating_sub(4800);
    let tail = slice::from_raw_parts((*p).storage.as_ptr().add(start).cast::<f32>(), n - start);
    super::meter::measure(tail).0
}
// Only after stopping the stream and joining the consumer.
#[no_mangle]
pub unsafe extern "C" fn capture_final(p: *const Capture, out: *mut f32) {
    let signal = &*(*p).signal.get();
    *out = (signal.energy / (capture_len(p).max(1) as f64)).sqrt() as f32;
    *out.add(1) = signal.peak;
}
#[no_mangle]
pub unsafe extern "C" fn capture_free(p: *mut Capture) {
    drop(Box::from_raw(p));
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn bounded_prefix_and_signal() {
        unsafe {
            let p = capture_new(1025);
            assert!(!p.is_null());
            let push = |x: &[f32]| append(&*p, x.as_ptr(), x.len() as u32, 0);
            assert_eq!(push(&[0.5; 512]), 0);
            assert_eq!(push(&[-0.5; 512]), 0);
            assert_eq!(push(&[1.]), 0);
            let mut values = [0.; 1025];
            assert!(!capture_copy(p, 1, 1025, values.as_mut_ptr()));
            assert_eq!(push(&[0.25]), 2);
            assert_eq!(capture_failed(p), 2);
            assert!(capture_copy(p, 0, 1025, values.as_mut_ptr()));
            assert_eq!((values[0], values[512], values[1024]), (0.5, -0.5, 1.));
            let mut info = [0.; 2];
            capture_final(p, info.as_mut_ptr());
            assert_eq!(info[1], 1.);
            assert!((info[0] - capture_level(p)).abs() < 0.00001);
            capture_free(p);
        }
    }
}
