use crate::{
    bjt::{limit, stamp_bjt},
    mosfet::stamp_mosfet,
    stamp::Stamp,
};
use std::slice;

const RAMP: u8 = 1;
const DC_NEWTON: u8 = 2;
const AC: u8 = 3;
const TRAP: u8 = 4;
const BE: u8 = 5;
const PREPARE: u8 = 6;
const COMMIT: u8 = 7;

fn omega_real(z: f64) -> f64 {
    // Solve exp(y) + y = z for log(omega(z)), avoiding exp(z) overflow.
    if z < -36.0 {
        return z.exp();
    }
    let mut y = if z <= 0.0 {
        z
    } else if z <= 1.0 {
        0.0
    } else {
        z.ln()
    };
    for _ in 0..32 {
        let w = y.exp();
        let step = ((w - z) + y) / (w + 1.0);
        y -= step;
        if step.abs() <= 4.0 * f64::EPSILON * y.abs().max(1.0) {
            break;
        }
    }
    y.exp()
}

pub(crate) fn diode_response(p: &[f64], v: f64) -> (f64, f64) {
    let (isat, thermal, vt, limit, rs, knee, rr) = (p[0], p[1], p[2], p[3], p[4], p[5], p[6]);
    let (mut current, mut conductance) = if rs != 0.0 {
        let scale = isat * rs / thermal;
        let w = omega_real(scale.ln() + scale + v / thermal);
        (thermal / rs * w - isat, w / (rs * (1.0 + w)))
    } else {
        let bounded = if v > limit { limit } else { v.max(-50.0) };
        let exponential = (bounded / thermal).exp();
        (isat * (exponential - 1.0), isat * exponential / thermal)
    };
    if rr != 0.0 {
        let reverse = (-v - knee) / vt;
        let softplus = reverse.max(0.0) + (-reverse.abs()).exp().ln_1p();
        let logistic = if reverse >= 0.0 {
            1.0 / (1.0 + (-reverse).exp())
        } else {
            let exponential = reverse.exp();
            exponential / (1.0 + exponential)
        };
        current -= vt * softplus / rr;
        conductance += logistic / rr;
    }
    (current, conductance.max(1e-12))
}

/// # Safety
/// The bridge supplies nonoverlapping contiguous buffers. Each command has
/// ten integer fields, eight parameters and two mutable state values.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn nodalab_assemble_netlist_v2(
    count: usize,
    size: usize,
    mode: u8,
    value: f64,
    dt: f64,
    commands: *const isize,
    params: *const f64,
    states: *mut f64,
    solution: *const f64,
    matrix: *mut f64,
    rhs: *mut f64,
) {
    let stride = if mode == AC { 2 } else { 1 };
    let (commands, params, states, solution, matrix, rhs) = unsafe {
        (
            slice::from_raw_parts(commands, 10 * count),
            slice::from_raw_parts(params, 8 * count),
            slice::from_raw_parts_mut(states, 2 * count),
            slice::from_raw_parts(solution, size),
            slice::from_raw_parts_mut(
                matrix,
                if mode >= PREPARE {
                    0
                } else {
                    stride * size * size
                },
            ),
            slice::from_raw_parts_mut(rhs, if mode >= PREPARE { 0 } else { stride * size }),
        )
    };
    let mut out = Stamp::new(matrix, rhs, size, stride);
    let voltage = |node: Option<usize>| node.map_or(0.0, |n| solution[n]);
    for ((cmd, p), state) in commands
        .chunks_exact(10)
        .zip(params.chunks_exact(8))
        .zip(states.chunks_exact_mut(2))
    {
        let [a, b, c, d, e, f, g, h, k] = [
            cmd[1], cmd[2], cmd[3], cmd[4], cmd[5], cmd[6], cmd[7], cmd[8], cmd[9],
        ]
        .map(|pin| usize::try_from(pin).ok());
        let opcode = cmd[0];
        if mode == PREPARE || mode == DC_NEWTON {
            if opcode == 6 && (mode == PREPARE || value != 0.0) {
                let coil = (voltage(a) - voltage(b)).abs();
                if state[0] != 0.0 && coil <= p[2] {
                    state[0] = 0.0;
                } else if state[0] == 0.0 && coil >= p[1] {
                    state[0] = 1.0;
                }
            }
            if mode == PREPARE {
                if opcode == 7 {
                    let ground = voltage(a);
                    let span = (voltage(h) - ground).max(0.0);
                    let control = voltage(e);
                    let threshold = if control > ground + 0.1 {
                        control
                    } else {
                        ground + 2.0 * span / 3.0
                    };
                    let trigger = ground + (threshold - ground) / 2.0;
                    if voltage(d) < ground + 0.7 || voltage(f) >= threshold {
                        state[0] = 0.0;
                    } else if voltage(b) <= trigger {
                        state[0] = 1.0;
                    }
                }
                continue;
            }
        }
        if opcode == 19 {
            let v = voltage(a) - voltage(b);
            if mode == AC {
                out.admittance(a, b, 0.0, value * crate::junction::charge(p, v).1);
            } else if mode == COMMIT {
                let q = crate::junction::charge(p, v).0;
                let previous = crate::junction::charge(p, state[0]).0;
                state[1] = 2.0 * (q - previous) / dt - state[1];
                state[0] = v;
            } else if mode == TRAP || mode == BE {
                let (q, cap) = crate::junction::charge(p, v);
                let previous = crate::junction::charge(p, state[0]).0;
                let rate = if mode == BE { 1.0 / dt } else { 2.0 / dt };
                let history = if mode == TRAP { state[1] } else { 0.0 };
                let g = rate * cap;
                out.diode(a, b, g, rate * (q - previous) - history - g * v);
            }
            continue;
        }
        if mode == COMMIT {
            if opcode == 3 || (opcode == 4 && k.is_some()) {
                let next = if opcode == 3 {
                    voltage(a) - voltage(b)
                } else {
                    voltage(k)
                };
                state[1] = -state[1] + (2.0 * p[0] / dt) * (next - state[0]);
                state[0] = next;
            }
            continue;
        }

        let transient = mode == TRAP || mode == BE;
        let actual_bias = transient || mode == RAMP || mode == DC_NEWTON;
        match opcode {
            1 | 2 => {
                let amplitude = match (mode, opcode) {
                    (AC, _) => p[1],
                    (RAMP, _) => p[0] * value,
                    _ => p[0],
                };
                if opcode == 1 {
                    out.branch(a, b, k);
                    out.current(k, amplitude);
                } else {
                    out.current(a, -amplitude);
                    out.current(b, amplitude);
                }
            }
            3 | 4 => {
                if mode == AC {
                    let imaginary = if opcode == 3 {
                        value * p[0]
                    } else if value == 0.0 {
                        0.0
                    } else {
                        -1.0 / (value * p[0])
                    };
                    out.admittance(a, b, 0.0, imaginary);
                } else if opcode == 4 || transient {
                    let y = if transient {
                        (if mode == BE { 1.0 } else { 2.0 }) * p[0] / dt
                    } else {
                        0.0
                    };
                    let history = if mode == TRAP { state[1] } else { 0.0 };
                    let injection = if transient {
                        y * state[0] + history
                    } else {
                        0.0
                    };
                    if opcode == 3 {
                        out.diode(a, b, y, -injection);
                    } else {
                        out.branch(a, b, k);
                        out.term(k, k, -y);
                        out.current(k, -injection);
                    }
                }
            }
            5 => {
                let peak = if p[6] != 0.0 {
                    p[0] * 2.0_f64.sqrt()
                } else {
                    p[0]
                };
                let phase = p[2].to_radians();
                out.branch(a, b, k);
                if mode == AC {
                    let rms = if p[6] != 0.0 {
                        p[0]
                    } else {
                        p[0] / 2.0_f64.sqrt()
                    };
                    let (sin, cos) = phase.sin_cos();
                    out.injection(k, rms * cos, rms * sin);
                } else if transient {
                    let theta = 2.0 * std::f64::consts::PI * p[1] * value + phase;
                    let frac = theta / (2.0 * std::f64::consts::PI);
                    let frac = frac - frac.floor();
                    let waveform = match p[5] as u8 {
                        1 => {
                            if frac < p[4] {
                                1.0
                            } else {
                                -1.0
                            }
                        }
                        2 => 1.0 - 4.0 * (frac - 0.5).abs(),
                        _ => theta.sin(),
                    };
                    out.current(k, p[3] + peak * waveform);
                } else {
                    let average = if p[5] == 1.0 {
                        peak * (2.0 * p[4] - 1.0)
                    } else {
                        0.0
                    };
                    out.current(k, p[3] + average);
                }
            }
            6 => {
                out.admittance(a, b, 1000.0, 0.0);
                out.admittance(a, b, -(1000.0 - 1.0 / p[0].max(1e-3)), 0.0);
                out.admittance(c, d, if state[0] != 0.0 { 1000.0 } else { 1e-9 }, 0.0);
            }
            7 => {
                let target = if transient || mode == DC_NEWTON {
                    voltage(if state[0] != 0.0 { h } else { a })
                } else {
                    0.0
                };
                out.term(c, c, 0.02);
                out.current(c, 0.02 * target);
                let discharge = if state[0] == 0.0 { 0.1 } else { 1e-12 };
                out.term(g, g, discharge);
                if g.is_some() {
                    out.term(a, a, discharge);
                    out.term(g, a, -discharge);
                    out.term(a, g, -discharge);
                }
            }
            8 | 9 => {
                if opcode == 8 {
                    stamp_bjt(&cmd[1..4], p, state, voltage, mode == AC, &mut out);
                } else {
                    stamp_mosfet(&cmd[1..4], p, state, voltage, mode == AC, &mut out);
                }
            }
            10 => {
                let trial = voltage(a) - voltage(b);
                if mode == AC {
                    let (_, conductance) = diode_response(p, trial);
                    out.admittance(a, b, conductance, 0.0);
                } else {
                    let v = limit(
                        if actual_bias {
                            trial
                        } else if a.is_some() && a != b {
                            state[0]
                        } else {
                            0.0
                        },
                        state[0],
                        p[1],
                        p[7],
                    );
                    state[0] = v;
                    let (current, conductance) = diode_response(p, v);
                    out.diode(a, b, conductance, current - conductance * v);
                }
            }
            11 => {
                let supply = voltage(c) - voltage(b);
                let desired = p[1]
                    + if p[0] != 0.0 {
                        supply / 2.0 + p[0] * (voltage(d) - voltage(e))
                    } else {
                        0.0
                    };
                let clipped = transient || mode == DC_NEWTON;
                let conductance = if clipped && (supply <= 0.0 || supply < p[2].max(p[3] + p[4])) {
                    1e-9
                } else {
                    1.0
                };
                let (gain, rail, offset) = if mode == AC {
                    (p[0], 0.0, 0.0)
                } else if conductance < 1.0 {
                    (0.0, 0.0, 0.0)
                } else if clipped && desired < p[3] {
                    (0.0, 0.0, p[3])
                } else if clipped && desired > supply - p[4] {
                    (0.0, 1.0, -p[4])
                } else {
                    (p[0], if p[0] != 0.0 { 0.5 } else { 0.0 }, p[1])
                };
                for (row, sign) in [(a, 1.0), (b, -1.0)] {
                    for (col, coef) in [
                        (a, 1.0),
                        (b, -1.0),
                        (d, -gain),
                        (e, gain),
                        (c, -rail),
                        (b, rail),
                    ] {
                        out.term(row, col, sign * coef * conductance);
                    }
                    out.current(row, sign * offset * conductance);
                }
            }
            12 | 13 | 14 => {
                let resistance = match opcode {
                    12 => p[0],
                    13 => p[2].max(p[0] * p[1]),
                    _ if p[0] != 0.0 => 1e-3,
                    _ => 1e9,
                };
                out.admittance(a, b, 1.0 / resistance, 0.0);
            }
            15 => {
                let (re, im) = (p[0], p[1]);
                if mode != AC {
                    if re.abs() >= 1e-12 {
                        out.admittance(a, b, 1.0 / re, 0.0);
                    }
                } else if re.hypot(im) >= 1e-12 {
                    let (y_re, y_im) = if re.abs() >= im.abs() {
                        let ratio = im / re;
                        let denominator = re + im * ratio;
                        (1.0 / denominator, -ratio / denominator)
                    } else {
                        let ratio = re / im;
                        let denominator = re * ratio + im;
                        (ratio / denominator, -1.0 / denominator)
                    };
                    out.admittance(a, b, y_re, y_im);
                }
            }
            16 => {
                if p[1] > 0.0 {
                    out.admittance(b, c, 1.0 / p[1], 0.0);
                }
                out.term(k, a, 1.0);
                out.term(a, k, 1.0);
                out.term(k, d, -1.0);
                out.term(d, k, -1.0);
                out.term(k, b, -p[0]);
                out.term(k, c, p[0]);
                if k.is_some() && a.is_some() && p[2] > 0.0 {
                    out.admittance(a, d, 1.0 / p[2], 0.0);
                }
            }
            17 => {
                if mode == AC || transient {
                    let terminals = [(a, 1.0), (b, -1.0), (c, -p[0]), (d, p[0])];
                    for (node, coefficient) in terminals {
                        out.term(node, k, coefficient);
                    }
                    for (node, coefficient) in terminals {
                        out.term(k, node, coefficient);
                        if transient {
                            out.term(node, node, 1e-9);
                        }
                    }
                } else {
                    out.admittance(a, b, 1.0 / p[1], 0.0);
                    out.admittance(c, d, 1.0 / p[1], 0.0);
                    out.term(k, k, 1.0);
                }
            }
            18 => {
                let polarity = p[0].signum();
                let available = polarity * (voltage(a) - voltage(b)) - p[1];
                let regulated = mode == AC || available >= p[0].abs();
                let conducting = regulated || available > 0.0;
                if !conducting {
                    out.term(k, k, 1.0);
                    out.admittance(c, b, 1e-9, 0.0);
                    continue;
                }
                // Output branch current enters the regulator. Its opposite is
                // drawn from the input, in addition to nominal bias current.
                out.branch(c, b, k);
                out.term(a, k, -1.0);
                out.term(b, k, 1.0);
                out.term(k, k, -0.05);
                if !regulated {
                    out.term(k, a, -1.0);
                    out.term(k, b, 1.0);
                }
                if mode != AC {
                    out.current(k, if regulated { p[0] } else { -polarity * p[1] });
                    out.current(a, -polarity * p[2]);
                    out.current(b, polarity * p[2]);
                }
            }
            _ => unreachable!("unsupported native stamp"),
        }
    }
}
