use crate::stamp::Stamp;

pub(crate) fn channel(p: &[f64], vgs: f64, vds: f64) -> (f64, f64, f64) {
    let (vth, kn, lambda) = (p[1], p[2], p[3]);
    if p[4] == 3.0 {
        return mos3(p, vgs - vth, vds);
    }
    let overdrive = vgs - vth;
    let modulation = 1.0 + lambda * vds;
    if overdrive <= 0.0 {
        (0.0, 0.0, 0.0)
    } else if vds < overdrive {
        let channel = overdrive * vds - 0.5 * (vds * vds);
        (
            kn * channel * modulation,
            kn * vds * modulation,
            kn * (overdrive - vds) * modulation + kn * channel * lambda,
        )
    } else {
        let channel = 0.5 * kn * (overdrive * overdrive);
        (
            channel * modulation,
            kn * overdrive * modulation,
            channel * lambda,
        )
    }
}

// Tied-body MOS3 channel with field-dependent mobility and optional carrier velocity limit.
fn mos3(p: &[f64], overdrive: f64, drain: f64) -> (f64, f64, f64) {
    if overdrive <= 0.0 {
        return (0.0, 0.0, 0.0);
    }
    let mobility_factor = 1.0 / (1.0 + p[5] * overdrive);
    let beta = p[2] * mobility_factor;
    let field_voltage = p[6];
    let inverse_critical = if field_voltage > 0.0 {
        mobility_factor / field_voltage
    } else {
        0.0
    };
    let saturated = if inverse_critical > 0.0 {
        let ratio = overdrive * inverse_critical;
        2.0 * overdrive / (1.0 + ratio + ratio.hypot(1.0))
    } else {
        overdrive
    };
    let channel_voltage = drain.min(saturated);
    let charge = (overdrive - 0.5 * channel_voltage) * channel_voltage;
    let denominator = 1.0 + channel_voltage * inverse_critical;
    let current = beta * charge / denominator;
    let gm = beta * channel_voltage / denominator - p[5] * mobility_factor * current / denominator;
    let drain_slope =
        (beta * (overdrive - channel_voltage) - current * inverse_critical) / denominator;
    if drain < saturated {
        (current, gm, drain_slope)
    } else {
        let headroom = overdrive - saturated;
        let saturation_slope = (1.0 - saturated * inverse_critical
            + headroom * p[5] * mobility_factor)
            / (1.0 + headroom * inverse_critical);
        (current, gm + drain_slope * saturation_slope, 0.0)
    }
}

/// # Safety
/// params has seven entries and output has three.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn nodalab_mosfet_point_v1(
    params: *const f64,
    vgs: f64,
    vds: f64,
    output: *mut f64,
) {
    let (p, result) = unsafe {
        (
            std::slice::from_raw_parts(params, 7),
            std::slice::from_raw_parts_mut(output, 3),
        )
    };
    let (current, gm, gds) = channel(p, vgs - vds.min(0.0), vds.abs());
    if vds < 0.0 {
        result.copy_from_slice(&[-current, -gm, gm + gds]);
    } else {
        result.copy_from_slice(&[current, gm, gds]);
    }
}

pub(crate) fn stamp_mosfet(
    pins: &[isize],
    p: &[f64],
    state: &mut [f64],
    voltage: impl Fn(Option<usize>) -> f64,
    small_signal: bool,
    out: &mut Stamp<'_>,
) {
    let [mut d, g, mut s] = [pins[0], pins[1], pins[2]].map(|n| usize::try_from(n).ok());
    let sign = p[0];
    let raw_vgs = sign * (voltage(g) - voltage(s));
    let raw_vds = sign * (voltage(d) - voltage(s));
    if !small_signal {
        state.copy_from_slice(&[raw_vgs, raw_vds]);
    }
    if raw_vds < 0.0 {
        std::mem::swap(&mut d, &mut s);
    }
    let vgs = raw_vgs - raw_vds.min(0.0);
    let vds = raw_vds.abs();
    let (ids, gm, gds) = channel(p, vgs, vds);
    let i_eq = sign * ids - sign * gm * vgs - sign * gds * vds;
    out.term(d, d, gds);
    out.term(s, s, gds);
    out.term(d, s, -gds);
    out.term(s, d, -gds);
    out.term(d, g, gm);
    out.term(d, s, -gm);
    out.term(s, g, -gm);
    out.term(s, s, gm);
    if !small_signal {
        out.current(d, -i_eq);
        out.current(s, i_eq);
    }
}
