use std::slice;

type SweepHost = extern "C" fn(f64, *mut f64) -> bool;

/// # Safety
/// frequencies has count entries. output contains count * width * 2 doubles.
/// The host writes one row of interleaved complex values per callback.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn nodalab_run_ac_sweep_v1(
    count: usize,
    width: usize,
    frequencies: *const f64,
    output: *mut f64,
    host: SweepHost,
) -> bool {
    let frequencies = unsafe { slice::from_raw_parts(frequencies, count) };
    let output = unsafe { slice::from_raw_parts_mut(output, count * width * 2) };
    for (&frequency, row) in frequencies.iter().zip(output.chunks_exact_mut(width * 2)) {
        if !host(2.0 * std::f64::consts::PI * frequency, row.as_mut_ptr()) {
            return false;
        }
    }
    true
}

/// # Safety
/// Buffers match the dimensions of the assembled MNA netlist. `matrix` is Aᵀ.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn nodalab_noise_sample_v2(
    size: usize,
    matrix: *const faer::c64,
    commands: *const isize,
    parameters: *const f64,
    count: usize,
    noise_parameters: *const f64,
    bias: *const f64,
    omega: f64,
    positive: usize,
    negative: usize,
    source: usize,
    kelvin: f64,
    reference_resistor: usize,
    excluded_resistor: usize,
    result: *mut f64,
) -> bool {
    use crate::sparse::{
        nodalab_factor_sparse_c64_v1, nodalab_free_sparse_c64_v1, nodalab_solve_sparse_c64_v1,
    };
    use faer::c64;

    if size == 0
        || positive > size
        || negative > size
        || positive == negative
        || source >= size
        || [
            matrix.cast::<u8>(),
            commands.cast(),
            parameters.cast(),
            noise_parameters.cast(),
            bias.cast(),
            result.cast(),
        ]
        .iter()
        .any(|ptr| ptr.is_null())
        || count > (isize::MAX as usize / std::mem::size_of::<isize>()) / 10
        || !omega.is_finite()
        || omega <= 0.0
        || !kelvin.is_finite()
        || kelvin <= 0.0
    {
        return false;
    }
    let (commands, parameters, noise_parameters, bias) = unsafe {
        (
            slice::from_raw_parts(commands, count * 10),
            slice::from_raw_parts(parameters, count * 8),
            slice::from_raw_parts(noise_parameters, count * 3),
            slice::from_raw_parts(bias, size),
        )
    };
    if commands
        .chunks_exact(10)
        .any(|row| row[1..4].iter().any(|&pin| pin >= size as isize))
    {
        return false;
    }
    let factor = unsafe { nodalab_factor_sparse_c64_v1(size, matrix) };
    if factor.is_null() {
        return false;
    }
    let mut drive = vec![c64::new(0.0, 0.0); size + 1];
    drive[positive].re += 1.0;
    drive[negative].re -= 1.0;
    let mut response = vec![c64::new(0.0, 0.0); size + 1];
    // Aᵀz = c gives each source-to-output transfer, including nonreciprocal gain.
    let solved =
        unsafe { nodalab_solve_sparse_c64_v1(factor, drive.as_ptr(), response.as_mut_ptr()) };
    unsafe { nodalab_free_sparse_c64_v1(factor) };
    if !solved {
        return false;
    }
    let node = |pin: isize| usize::try_from(pin).unwrap_or(size);
    let voltage = |pin: usize| bias.get(pin).copied().unwrap_or_default();
    let contribution = |a: usize, b: usize, density: f64| {
        let z = response[a] - response[b];
        density * (z.re * z.re + z.im * z.im)
    };
    const Q: f64 = 1.602_176_634e-19;
    const K: f64 = 1.380_649e-23;
    let thermal = 4.0 * K * kelvin;
    let mut power = 0.0;
    let mut dut_power = 0.0;
    let mut reference_power = 0.0;
    let frequency = omega / (2.0 * std::f64::consts::PI);
    for (index, ((cmd, p), noise)) in commands
        .chunks_exact(10)
        .zip(parameters.chunks_exact(8))
        .zip(noise_parameters.chunks_exact(3))
        .enumerate()
    {
        let flicker = |current: f64| {
            if noise[0] != 0.0 {
                noise[0] * current.abs().powf(noise[1]) / (frequency * noise[2])
            } else {
                0.0
            }
        };
        let [a, b, c] = [cmd[1], cmd[2], cmd[3]].map(node);
        let power_at_output = match cmd[0] {
            8 => {
                let vbe = p[0] * (voltage(b) - voltage(c));
                let vbc = p[0] * (voltage(b) - voltage(a));
                let (be, bc) = crate::bjt::bjt_junctions(p, vbe, vbc);
                let early = crate::bjt::early_factor(vbc, p[7]).0;
                let collector = early * (be.current - bc.current) - bc.current / p[3];
                let base = be.current / p[2] + bc.current / p[3];
                contribution(a, c, 2.0 * Q * collector.abs())
                    + contribution(b, c, 2.0 * Q * base.abs() + flicker(base))
            }
            9 => {
                let vds = p[0] * (voltage(a) - voltage(c));
                let vgs = p[0] * (voltage(b) - voltage(c)) - vds.min(0.0);
                let overdrive = vgs - p[1];
                if overdrive <= 0.0 {
                    0.0
                } else {
                    let ratio = (1.0 - vds.abs() / overdrive).max(0.0);
                    let conductance =
                        (2.0 / 3.0) * p[2] * overdrive * (1.0 + ratio + ratio * ratio)
                            / (1.0 + ratio);
                    let (current, _, _) = crate::mosfet::channel(p, vgs, vds.abs());
                    contribution(a, c, thermal * conductance + flicker(current))
                }
            }
            10 => {
                let (current, conductance) =
                    crate::netlist::diode_response(p, voltage(a) - voltage(b));
                let series = p[4];
                let transfer = (1.0 - series * conductance).clamp(0.0, 1.0);
                contribution(
                    a,
                    b,
                    2.0 * Q * current.abs() * transfer * transfer
                        + thermal * series * conductance * conductance,
                )
            }
            12 if p[0] > 0.0 => contribution(a, b, thermal / p[0]),
            12 => return false,
            _ => 0.0,
        };
        power += power_at_output;
        if index == reference_resistor && cmd[0] == 12 {
            reference_power = contribution(a, b, 4.0 * K * 290.0 / p[0]);
        } else if index != excluded_resistor {
            dut_power += power_at_output;
        }
    }
    let output = power.sqrt();
    let gain = response[source].re.hypot(response[source].im);
    if !output.is_finite() || !gain.is_finite() {
        return false;
    }
    unsafe {
        *result = output;
        *result.add(1) = if gain > 0.0 { output / gain } else { f64::NAN };
        *result.add(2) = if reference_power > 0.0 {
            10.0 * (dut_power / reference_power).ln_1p() / std::f64::consts::LN_10
        } else {
            f64::NAN
        };
    }
    true
}

/// # Safety
/// The frequencies and densities each contain count entries.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn nodalab_noise_band_rms_v1(
    count: usize,
    hz: *const f64,
    density: *const f64,
) -> f64 {
    if count < 2 || hz.is_null() || density.is_null() || count > isize::MAX as usize / 8 {
        return f64::NAN;
    }
    let (hz, density) = unsafe {
        (
            slice::from_raw_parts(hz, count),
            slice::from_raw_parts(density, count),
        )
    };
    let mut variance = 0.0;
    for (frequency, voltage) in hz.windows(2).zip(density.windows(2)) {
        let (f0, f1) = (frequency[0], frequency[1]);
        let (v0, v1) = (voltage[0], voltage[1]);
        if !f0.is_finite()
            || !f1.is_finite()
            || f0 <= 0.0
            || f1 <= f0
            || !v0.is_finite()
            || !v1.is_finite()
            || v0 < 0.0
            || v1 < 0.0
        {
            return f64::NAN;
        }
        let v0_sq = v0 * v0;
        let v1_sq = v1 * v1;
        let interval = if v0_sq > 0.0 && v1_sq > 0.0 {
            // Interpolate power as f^exponent, integrating both white and 1/f noise exactly.
            let log_width = ((f1 - f0) / f0).ln_1p();
            let log_area = (v1_sq.ln() - v0_sq.ln()) + log_width;
            let weight = if log_area.abs() < 1e-8 {
                1.0
            } else {
                log_area.exp_m1() / log_area
            };
            v0_sq * f0 * log_width * weight
        } else {
            0.5 * (v0_sq + v1_sq) * (f1 - f0)
        };
        variance += interval;
    }
    if variance.is_finite() {
        variance.sqrt()
    } else {
        f64::NAN
    }
}
