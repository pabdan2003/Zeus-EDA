use crate::digital::{nodalab_digital_at_v1, Digital};
use std::slice;

#[repr(C)]
pub struct AdcConfig {
    reference: f64,
    lsb: f64,
    offset: f64,
    bits: u32,
    encoding: u8,
}

#[repr(C)]
pub struct AdcSample {
    code: i64,
    encoded: u64,
}

fn rising(clock: i64, previous: &mut i64) -> bool {
    let triggered = clock == 1 && *previous == 0;
    *previous = clock;
    triggered
}

fn triggered(clocks: Option<&[i64]>, index: usize, previous: &mut i64) -> bool {
    clocks.is_none_or(|levels| rising(levels[index], previous))
}

unsafe fn optional_slice<'a, T>(pointer: *const T, count: usize) -> Option<&'a [T]> {
    if pointer.is_null() {
        None
    } else {
        Some(unsafe { slice::from_raw_parts(pointer, count) })
    }
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn nodalab_mixed_digital_inputs_v1(
    digital: &Digital,
    nets: *const u32,
    width: usize,
    times: *const f64,
    count: usize,
    output: *mut i64,
) {
    let nets = unsafe { slice::from_raw_parts(nets, width) };
    let times = unsafe { slice::from_raw_parts(times, count) };
    let output = unsafe { slice::from_raw_parts_mut(output, count) };
    for (&time, word) in times.iter().zip(output) {
        *word = nets.iter().enumerate().fold(0, |code, (bit, &net)| {
            code | (i64::from(nodalab_digital_at_v1(digital, net, time)) << bit)
        });
    }
}

#[unsafe(no_mangle)]
pub extern "C" fn nodalab_mixed_quantize_v1(cfg: &AdcConfig, voltage: f64) -> i64 {
    let max_code = ((1_u64 << cfg.bits) - 1) as i64;
    if voltage >= cfg.reference {
        max_code
    } else {
        ((voltage.max(0.0) / cfg.lsb) as i64).min(max_code)
    }
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn nodalab_mixed_adc_v1(
    cfg: &AdcConfig,
    pos: *const f64,
    neg: *const f64,
    clocks: *const i64,
    previous: &mut i64,
    output: *mut AdcSample,
    count: usize,
) {
    let pos = unsafe { optional_slice(pos, count) };
    let neg = unsafe { optional_slice(neg, count) };
    let clocks = unsafe { optional_slice(clocks, count) };
    let output = unsafe { slice::from_raw_parts_mut(output, count) };
    for (index, sample) in output.iter_mut().enumerate() {
        if !triggered(clocks, index, previous) {
            sample.code = -1;
            continue;
        }
        let mut voltage = pos.map_or(0.0, |values| values[index]);
        if let Some(values) = neg {
            voltage -= values[index];
        }
        let code = nodalab_mixed_quantize_v1(cfg, voltage - cfg.offset) as u64;
        let encoded = match cfg.encoding {
            1 => code ^ (code >> 1),
            2 => code.wrapping_sub(1 << (cfg.bits - 1)) & ((1 << cfg.bits) - 1),
            _ => code,
        };
        *sample = AdcSample { code: code as i64, encoded };
    }
}

#[repr(C)]
pub struct DacSample {
    converted: bool,
    voltage: f64,
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn nodalab_mixed_dac_v1(
    bits: u32,
    encoding: u8,
    lsb: f64,
    words: *const i64,
    clocks: *const i64,
    previous: &mut i64,
    output: *mut DacSample,
    count: usize,
) {
    let words = unsafe { slice::from_raw_parts(words, count) };
    let clocks = unsafe { optional_slice(clocks, count) };
    let output = unsafe { slice::from_raw_parts_mut(output, count) };
    for (index, (&word, sample)) in words.iter().zip(output).enumerate() {
        sample.converted = triggered(clocks, index, previous);
        if !sample.converted {
            continue;
        }
        let code = match encoding {
            1 if word >= 0 => {
                let mut code = word;
                let mut mask = word >> 1;
                while mask != 0 {
                    code ^= mask;
                    mask >>= 1;
                }
                code
            }
            2 if word >= 1 << (bits - 1) => (word as i128 - (1_i128 << bits)) as i64,
            _ => word,
        };
        sample.voltage = code as f64 * lsb;
    }
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn nodalab_mixed_compare_v1(
    reference: f64,
    hysteresis: f64,
    pos: *const f64,
    neg: *const f64,
    previous: &mut u8,
    output: *mut u8,
    count: usize,
) {
    let pos = unsafe { optional_slice(pos, count) };
    let neg = unsafe { optional_slice(neg, count) };
    let output = unsafe { slice::from_raw_parts_mut(output, count) };
    let band = hysteresis / 2.0;
    for (index, sample) in output.iter_mut().enumerate() {
        let diff = pos.map_or(0.0, |values| values[index])
            - neg.map_or(0.0, |values| values[index]) - reference;
        if diff > band {
            *previous = 1;
        } else if diff < -band {
            *previous = 0;
        }
        *sample = *previous;
    }
}

#[derive(Default)]
pub struct Pwm {
    history: Vec<(f64, i64)>,
    duty: f64,
}

#[unsafe(no_mangle)]
pub extern "C" fn nodalab_mixed_pwm_new_v1() -> *mut Pwm {
    Box::into_raw(Box::new(Pwm::default()))
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn nodalab_mixed_pwm_free_v1(pwm: *mut Pwm) {
    drop(unsafe { Box::from_raw(pwm) });
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn nodalab_mixed_pwm_v1(
    pwm: &mut Pwm,
    window: f64,
    vmax: f64,
    times: *const f64,
    levels: *const i64,
    output: *mut f64,
    count: usize,
) -> f64 {
    let times = unsafe { slice::from_raw_parts(times, count) };
    let levels = unsafe { slice::from_raw_parts(levels, count) };
    let output = unsafe { slice::from_raw_parts_mut(output, count) };
    for ((&time, &level), voltage) in times.iter().zip(levels).zip(output) {
        pwm.history.push((time, level));
        pwm.history.retain(|&(at, _)| at >= time - window);
        let points = &pwm.history;
        if points.len() < 2 {
            pwm.duty = 0.0;
            *voltage = level as f64 * vmax;
        } else {
            let total = points[points.len() - 1].0 - points[0].0;
            let high = points.windows(2).filter(|p| p[0].1 == 1)
                .fold(0.0, |sum, p| sum + (p[1].0 - p[0].0));
            pwm.duty = if total > 0.0 { high / total } else { 0.0 };
            *voltage = pwm.duty * vmax;
        }
    }
    pwm.duty
}

#[unsafe(no_mangle)]
pub extern "C" fn nodalab_mixed_hold_v1(
    input: f64,
    clock: i64,
    time: f64,
    previous: &mut i64,
    voltage: &mut f64,
    sampled_at: &mut f64,
) {
    if rising(clock, previous) {
        *voltage = input;
        *sampled_at = time;
    }
}

// The callback exchanges circuit data and can stop the timeline after a failed solve.
#[unsafe(no_mangle)]
pub extern "C" fn nodalab_mixed_run_v1(
    stop: f64,
    width: f64,
    step: extern "C" fn(usize, f64, f64) -> bool,
) -> bool {
    if !stop.is_finite() || (stop > 0.0 && !(width > 0.0)) {
        return false;
    }
    let mut start = 0.0;
    let mut index = 0;
    while start < stop {
        let end = (start + width).min(stop);
        if end <= start {
            return false;
        }
        if !step(index, start, end) {
            break;
        }
        start = end;
        index += 1;
    }
    true
}
