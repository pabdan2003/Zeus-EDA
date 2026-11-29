use crate::stamp::Stamp;

pub(crate) fn stamp_mosfet(
    pins: &[isize], p: &[f64], state: &mut [f64],
    voltage: impl Fn(Option<usize>) -> f64, out: &mut Stamp<'_>,
) {
    let [d, g, s] = [pins[0], pins[1], pins[2]].map(|n| usize::try_from(n).ok());
    let (sign, vth, kn, lambda) = (p[0], p[1], p[2], p[3]);
    let vgs = sign * (voltage(g) - voltage(s));
    let vds = sign * (voltage(d) - voltage(s));
    state.copy_from_slice(&[vgs, vds]);
    let overdrive = vgs - vth;
    let modulation = 1.0 + lambda * vds;
    let (ids, gm, gds) = if overdrive <= 0.0 {
        (0.0, 0.0, 0.0)
    } else if vds < overdrive {
        let channel = overdrive * vds - 0.5 * (vds * vds);
        (kn * channel * modulation,
         kn * vds * modulation,
         kn * (overdrive - vds) * modulation + kn * channel * lambda)
    } else {
        let channel = 0.5 * kn * (overdrive * overdrive);
        (channel * modulation, kn * overdrive * modulation, channel * lambda)
    };
    let i_eq = sign * ids - sign * gm * vgs - sign * gds * vds;
    out.term(d, d, gds);
    out.term(s, s, gds);
    out.term(d, s, -gds);
    out.term(s, d, -gds);
    out.term(d, g, sign * gm);
    out.term(d, s, -sign * gm);
    out.term(s, g, -sign * gm);
    out.term(s, s, sign * gm);
    out.current(d, -sign * i_eq);
    out.current(s, sign * i_eq);
}
