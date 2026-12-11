// Depletion charge and its derivative, with the SPICE continuation above FC·VJ.
pub(crate) fn charge(p: &[f64], voltage: f64) -> (f64, f64) {
    let (c0, potential, grading, forward_limit, sign) = (p[0], p[1], p[2], p[3], p[4]);
    let v = sign * voltage;
    let cutoff = forward_limit * potential;
    let lower = v.min(cutoff);
    let log_factor = (-lower / potential).ln_1p();
    let integral = if (1.0 - grading).abs() < 1e-9 {
        -log_factor
    } else {
        -((1.0 - grading) * log_factor).exp_m1() / (1.0 - grading)
    };
    let mut q = c0 * potential * integral;
    let mut c = c0 * (-grading * log_factor).exp();
    if v > cutoff {
        let dv = v - cutoff;
        let slope = grading * c / (potential - cutoff);
        q += c * dv + 0.5 * slope * dv * dv;
        c += slope * dv;
    }
    if p[5] > 0.0 {
        let dv = (v - 0.85).max(0.0);
        let exponent = v.min(0.85) / p[6];
        let derivative = p[5] * exponent.exp() / p[6];
        q += p[5] * exponent.exp_m1() + derivative * dv;
        c += derivative;
    }
    (sign * q, c)
}
