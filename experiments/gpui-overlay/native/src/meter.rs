use std::sync::atomic::{AtomicU64, Ordering};

// A single PortAudio writer. Readers only access the packed atomic snapshot.
// No locks, allocations, Python callbacks or audio storage on the audio thread.
#[derive(Default)]
pub struct Meter {
    published: AtomicU64,
    state: std::cell::UnsafeCell<Envelope>,
}
#[derive(Default)]
struct Envelope {
    shown: f32,
    hold: f32,
    warning: u32,
    quiet: f32,
    seq: u32,
}

pub(super) fn measure(samples: &[f32]) -> (f32, f32) {
    let (mut squares, mut peak) = (0., 0f32);
    for &v in samples {
        squares += v * v;
        peak = peak.max(v.abs());
    }
    ((squares / samples.len() as f32).sqrt(), peak)
}
fn db(x: f32) -> f32 {
    20. * x.max(1e-6).log10()
}
impl Envelope {
    fn push(&mut self, samples: &[f32]) -> u64 {
        let dt = samples.len() as f32 / 16000.;
        let (rms, peak) = measure(samples);
        let target = db(rms).max(db(peak) - 12.).clamp(-60., 0.) + 60.;
        self.shown = target.max(self.shown - 55. * dt);
        self.quiet = if peak < 0.001 { self.quiet + dt } else { 0. };
        let danger = if peak >= 0.999 {
            4
        } else if db(peak) >= -3. {
            3
        } else {
            0
        };
        self.hold -= dt;
        if self.hold <= 0. || danger >= self.warning {
            self.warning = danger;
            self.hold = 0.28;
        }
        let band = if self.warning != 0 {
            self.warning
        } else if self.quiet > 0.8 {
            0
        } else if self.shown < 30. {
            1
        } else {
            2
        };
        self.seq = self.seq.wrapping_add(1);
        ((self.seq as u64) << 32) | ((band as u64) << 8) | (self.shown * 100. / 60.).round() as u64
    }
}
#[no_mangle]
pub extern "C" fn meter_new() -> *mut Meter {
    Box::into_raw(Box::default())
}
#[no_mangle]
pub unsafe extern "C" fn meter_free(p: *mut Meter) {
    drop(Box::from_raw(p));
}
#[no_mangle]
pub unsafe extern "C" fn meter_read(p: *const Meter) -> u64 {
    (*p).published.load(Ordering::Acquire)
}
// PaStreamCallback uses C unsigned long (32 bits even on Win64).
#[no_mangle]
pub unsafe extern "C" fn meter_callback(
    input: *const f32,
    _: *mut u8,
    frames: u32,
    _: *const u8,
    _: u32,
    p: *mut Meter,
) -> i32 {
    if input.is_null() || frames == 0 || p.is_null() {
        return 0;
    }
    let word = (&mut *(*p).state.get()).push(std::slice::from_raw_parts(input, frames as usize));
    (*p).published.store(word, Ordering::Release);
    0
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn calibration() {
        let tone: Vec<_> = (0..160)
            .map(|i| (i as f32 * std::f32::consts::PI / 8.).sin() * 0.5)
            .collect();
        let (r, p) = measure(&tone);
        assert!((db(r) + 9.031).abs() < 0.01 && (db(p) + 6.021).abs() < 0.01);
        let mut e = Envelope::default();
        let band = |word: u64| (word >> 8) & 255;
        assert_eq!(band(e.push(&[0.; 160])), 1);
        for _ in 0..90 {
            e.push(&[0.; 160]);
        }
        assert_eq!(band(e.push(&[0.; 160])), 0);
        assert_eq!(band(e.push(&[0.01; 160])), 1);
        assert_eq!(band(e.push(&tone)), 2);
        assert_eq!(band(e.push(&[0.8; 160])), 3);
        let mut pulse = [0.; 160];
        pulse[3] = 1.;
        assert_eq!(band(e.push(&pulse)), 4);
        for _ in 0..15 {
            assert_eq!(band(e.push(&[0.; 160])), 4);
        }
        for _ in 0..90 {
            assert_eq!(band(e.push(&[1.; 160])), 4);
        }
        assert!(e.push(&[0.; 160]) & 255 >= 98);
    }
}
