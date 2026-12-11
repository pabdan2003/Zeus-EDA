use crate::stamp::Stamp;

pub(crate) fn limit(voltage: f64, previous: f64, thermal: f64, critical: f64) -> f64 {
    let delta = voltage - previous;
    if voltage > critical && delta.abs() > 2.0 * thermal {
        if previous > 0.0 {
            let step = 1.0 + delta / thermal;
            if step > 0.0 {
                return previous + thermal * step.ln();
            }
            return critical;
        }
        return thermal * (voltage / thermal).max(1.0).ln();
    }
    voltage
}

pub(crate) struct Junction {
    pub current: f64,
    conductance: f64,
}

fn junction(voltage: f64, isat: f64, thermal: f64) -> Junction {
    let exponent = voltage.min(0.85) / thermal;
    Junction {
        current: isat * exponent.exp_m1(),
        conductance: isat * exponent.exp() / thermal,
    }
}

pub(crate) fn bjt_junctions(p: &[f64], vbe: f64, vbc: f64) -> (Junction, Junction) {
    (
        junction(vbe, p[1], p[4] * p[5]),
        junction(vbc, p[1], p[4] * p[6]),
    )
}

pub(crate) fn early_factor(vbc: f64, vaf: f64) -> (f64, f64) {
    if vaf == 0.0 {
        (1.0, 0.0)
    } else if vbc < vaf {
        (1.0 - vbc / vaf, -1.0 / vaf)
    } else {
        (0.0, 0.0)
    }
}

pub(crate) fn stamp_bjt(
    pins: &[isize],
    p: &[f64],
    state: &mut [f64],
    voltage: impl Fn(Option<usize>) -> f64,
    small_signal: bool,
    out: &mut Stamp<'_>,
) {
    let [c, b, e] = [pins[0], pins[1], pins[2]].map(|n| usize::try_from(n).ok());
    let [sign, isat, bf, br, thermal, nf, nr, vaf] =
        [p[0], p[1], p[2], p[3], p[4], p[5], p[6], p[7]];
    let limited = |value, previous, vt: f64| {
        if small_signal {
            value
        } else {
            let critical = vt * (vt / (2.0_f64.sqrt() * isat.max(1e-30))).ln();
            limit(value, previous, vt, critical)
        }
    };
    let vbe = limited(sign * (voltage(b) - voltage(e)), state[0], thermal * nf);
    let vbc = limited(sign * (voltage(b) - voltage(c)), state[1], thermal * nr);
    if !small_signal {
        state.copy_from_slice(&[vbe, vbc]);
    }

    let (be, bc) = bjt_junctions(p, vbe, vbc);
    let gbe = be.conductance / bf;
    let gbc = bc.conductance / br;
    out.admittance(b, e, gbe, 0.0);
    out.admittance(b, c, gbc, 0.0);

    let (early, slope) = early_factor(vbc, vaf);
    let transport = be.current - bc.current;
    let d_be = early * be.conductance;
    let d_bc = slope * transport - early * bc.conductance;
    for (col, coefficient) in [(b, d_be + d_bc), (c, -d_bc), (e, -d_be)] {
        out.term(c, col, coefficient);
        out.term(e, col, -coefficient);
    }
    if !small_signal {
        let offset_be = sign * (be.current / bf - gbe * vbe);
        let offset_bc = sign * (bc.current / br - gbc * vbc);
        let offset_transport = sign * (early * transport - d_be * vbe - d_bc * vbc);
        out.current(b, -offset_be - offset_bc);
        out.current(c, offset_bc - offset_transport);
        out.current(e, offset_be + offset_transport);
    }
}
