use std::f64::consts::{SQRT_2, TAU};
use std::slice;

#[repr(C)]
#[derive(Clone, Copy)]
pub struct Sample {
    pub(crate) time: f64,
    pub(crate) value: f64,
}

#[repr(C)]
pub struct Harmonic {
    rms: f64,
    phase_deg: f64,
}

// Integrate the linear interpolant over a whole number of periods. Adaptive
// transient steps are accepted without treating them as uniform FFT samples.
fn analyze(samples: &[Sample], hz: f64, output: &mut [Harmonic]) -> Result<(f64, f64), i32> {
    if samples.len() < 3
        || !hz.is_finite()
        || hz <= 0.0
        || output.is_empty()
        || output.len() > 64
        || samples
            .iter()
            .any(|s| !s.time.is_finite() || !s.value.is_finite())
        || samples.windows(2).any(|pair| pair[0].time > pair[1].time)
    {
        return Err(1);
    }
    let end = samples.last().unwrap().time;
    let periods = (end - samples[0].time) * hz;
    if !periods.is_finite() || periods < 1.0 - 1e-9 {
        return Err(2);
    }
    let duration = (periods + 1e-9).floor() / hz;
    let start = (end - duration).max(samples[0].time);
    let duration = end - start;
    if duration <= 0.0 {
        return Err(2);
    }
    let first = samples
        .partition_point(|s| s.time <= start)
        .saturating_sub(1);
    let mut segments = Vec::with_capacity(samples.len() - first);
    let maximum_step = 0.25 / (hz * output.len() as f64);
    let mut dc = 0.0;
    for pairs in samples[first..].windows(2) {
        let [left, right] = [pairs[0], pairs[1]];
        let t0 = left.time.max(start);
        let step = right.time - t0;
        if step <= 0.0 {
            continue;
        }
        if right.time - left.time > maximum_step * (1.0 + 1e-9) {
            return Err(3);
        }
        let a =
            left.value + (right.value - left.value) * ((t0 - left.time) / (right.time - left.time));
        let b = right.value;
        let average = 0.5 * (a + b);
        let half_step = step / 2.0;
        dc += average * step;
        segments.push((t0 - start + half_step, half_step, average, b - a));
    }
    for (index, harmonic) in output.iter_mut().enumerate() {
        let omega = TAU * hz * (index + 1) as f64;
        let (mut real, mut imag) = (0.0, 0.0);
        for &(middle, half_step, average, change) in &segments {
            let q = omega * half_step;
            let (sinc, slope) = if q.abs() < 0.001 {
                (1.0 - q * q / 6.0, -q / 3.0 + q.powi(3) / 30.0)
            } else {
                let (sin, cos) = q.sin_cos();
                (sin / q, (q * cos - sin) / (q * q))
            };
            let even = 2.0 * half_step * average * sinc;
            let odd = half_step * change * slope;
            let (sin, cos) = (omega * middle).sin_cos();
            real += even * cos + odd * sin;
            imag += odd * cos - even * sin;
        }
        harmonic.rms = SQRT_2 * real.hypot(imag) / duration;
        harmonic.phase_deg = imag.atan2(real).to_degrees();
    }
    let fundamental = output[0].rms;
    let peak = samples[first..]
        .iter()
        .map(|sample| sample.value.abs())
        .fold(0.0, f64::max);
    let thd = if fundamental <= 1e-12 * peak {
        f64::NAN
    } else {
        output[1..]
            .iter()
            .map(|h| (h.rms / fundamental).powi(2))
            .sum::<f64>()
            .sqrt()
    };
    Ok((dc / duration, thd))
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn nodalab_fourier_v1(
    samples: *const Sample,
    count: usize,
    hz: f64,
    output: *mut Harmonic,
    harmonics: usize,
    dc: *mut f64,
    thd: *mut f64,
) -> i32 {
    if samples.is_null()
        || output.is_null()
        || dc.is_null()
        || thd.is_null()
        || count > isize::MAX as usize / size_of::<Sample>()
        || !(1..=64).contains(&harmonics)
    {
        return 1;
    }
    let samples = unsafe { slice::from_raw_parts(samples, count) };
    let output = unsafe { slice::from_raw_parts_mut(output, harmonics) };
    match analyze(samples, hz, output) {
        Ok((dc_value, thd_value)) => {
            unsafe {
                *dc = dc_value;
                *thd = thd_value
            };
            0
        }
        Err(error) => error,
    }
}
