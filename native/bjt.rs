use crate::stamp::Stamp;
// BJT linearization for the MNA netlist.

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

pub(crate) fn stamp_bjt(
    pins: &[isize], p: &[f64], state: &mut [f64],
    voltage: impl Fn(Option<usize>) -> f64, out: &mut Stamp<'_>,
) {
    let [c, b, e] = [pins[0], pins[1], pins[2]].map(|n| usize::try_from(n).ok());
    let [sign, isat, bf, br, thermal, critical] = [p[0], p[1], p[2], p[3], p[4], p[5]];
    let vbe = limit(sign * (voltage(b) - voltage(e)), state[0], thermal, critical);
    let vbc = limit(sign * (voltage(b) - voltage(c)), state[1], thermal, critical);
    state.copy_from_slice(&[vbe, vbc]);

    let exponential = |voltage: f64| {
        let clipped = if voltage > 0.85 { 0.85 } else { voltage };
        (clipped / thermal).exp()
    };
    let exp_be = exponential(vbe);
    let exp_bc = exponential(vbc);
    let is_be = isat / bf;
    let is_bc = isat / br;
    let gbe = is_be * exp_be / thermal;
    let gbc = is_bc * exp_bc / thermal;
    out.diode(b, e, gbe, sign * (is_be * (exp_be - 1.0) - gbe * vbe));
    out.diode(b, c, gbc, sign * (is_bc * (exp_bc - 1.0) - gbc * vbc));

    let gm_be = isat * exp_be / thermal;
    let gm_bc = isat * exp_bc / thermal;
    let i_norton = isat * (exp_be - exp_bc) - gm_be * vbe + gm_bc * vbc;
    out.term(c, b, gm_be);
    out.term(c, e, -gm_be);
    out.term(e, b, -gm_be);
    out.term(e, e, gm_be);
    out.term(c, b, -gm_bc);
    out.term(c, c, gm_bc);
    out.term(e, b, gm_bc);
    out.term(e, c, -gm_bc);
    out.current(c, -sign * i_norton);
    out.current(e, sign * i_norton);
}
