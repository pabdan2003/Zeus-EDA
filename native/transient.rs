use std::{slice, time::Instant};

#[repr(C)]
pub struct Config {
    size: usize,
    nodes: usize,
    max_steps: usize,
    max_nr: usize,
    duration: f64,
    dt_min: f64,
    dt_max: f64,
    tol_abs: f64,
    tol_rel: f64,
    nr_tol: f64,
    budget: f64,
    nonlinear: bool,
    estimate_lte: bool,
}

#[repr(C)]
pub struct Cursor {
    time: f64,
    dt: f64,
    last_error: f64,
    nr_done: usize,
    phase: u8,
}

const START: u8 = 0;
const NEWTON: u8 = 1;
const ESTIMATE: u8 = 2;
const ACCEPT: u8 = 3;

const COMPLETE: u8 = 0;
const PAUSED: u8 = 1;
const SINGULAR: u8 = 2;
const NO_CONVERGENCE: u8 = 3;
const HOST_ERROR: u8 = 4;

// Callback status: 0 success, 1 singular matrix, 2 host exception.
type Host = extern "C" fn(u8, f64, f64, *const f64, *mut f64) -> u8;

fn retry(state: &mut Cursor, minimum: f64) -> bool {
    if state.dt > minimum + 1e-15 {
        state.dt = (state.dt * 0.5).max(minimum);
        state.phase = START;
        true
    } else {
        false
    }
}

fn max_delta(a: &[f64], b: &[f64]) -> f64 {
    a.iter().zip(b).map(|(a, b)| (a - b).abs()).fold(0.0, f64::max)
}

/// Owns time stepping, Newton-Raphson, LTE and suspension. The host supplies
/// component stamps and linear algebra through a synchronous callback.
///
/// # Safety
/// The host must supply valid config and cursor pointers and two distinct
/// mutable buffers of config.size entries. The callback may access the
/// supplied array pointers only during its call.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn nodalab_run_transient_v1(
    config: *const Config,
    cursor: *mut Cursor,
    solution: *mut f64,
    trial: *mut f64,
    host: Host,
) -> u8 {
    let started = Instant::now();
    // SAFETY: buffer ownership and sizes are the caller's responsibility.
    let (cfg, state, x, iterate) = unsafe {
        (&*config, &mut *cursor,
         slice::from_raw_parts_mut(solution, (*config).size),
         slice::from_raw_parts_mut(trial, (*config).size))
    };
    let mut scratch = vec![0.0; cfg.size];
    let mut elapsed = 0.0;
    let mut steps = 0;
    let max_nr = if cfg.nonlinear { cfg.max_nr } else { 1 };

    while elapsed < cfg.duration && steps < cfg.max_steps {
        if started.elapsed().as_secs_f64() >= cfg.budget {
            return PAUSED;
        }
        let remaining = (cfg.duration - elapsed).max(cfg.dt_min);
        if state.phase != START && state.dt > remaining {
            state.phase = START;
        }
        if state.phase == START {
            state.dt = state.dt.min(remaining).max(cfg.dt_min);
            state.nr_done = 0;
            iterate.copy_from_slice(x);
            if host(START, state.time, state.dt, x.as_ptr(), scratch.as_mut_ptr()) != 0 {
                return HOST_ERROR;
            }
            state.phase = NEWTON;
            if started.elapsed().as_secs_f64() >= cfg.budget {
                return PAUSED;
            }
        }

        let trial_dt = state.dt;
        let trial_time = state.time + trial_dt;
        if state.phase == NEWTON {
            if state.nr_done >= max_nr {
                if retry(state, cfg.dt_min) {
                    continue;
                }
                return NO_CONVERGENCE;
            }
            let status = host(NEWTON, trial_time, state.dt, iterate.as_ptr(),
                              scratch.as_mut_ptr());
            if status > 1 {
                return HOST_ERROR;
            }
            if status == 1 || scratch.iter().any(|number| !number.is_finite()) {
                state.last_error = f64::INFINITY;
                if retry(state, cfg.dt_min) {
                    continue;
                }
                return SINGULAR;
            }
            state.nr_done += 1;
            state.last_error = max_delta(&scratch[..cfg.nodes], &iterate[..cfg.nodes]);
            iterate.copy_from_slice(&scratch);
            if cfg.nonlinear && state.last_error >= cfg.nr_tol {
                continue;
            }
            state.phase = if cfg.estimate_lte { ESTIMATE } else { ACCEPT };
        }

        if state.phase == ESTIMATE {
            if started.elapsed().as_secs_f64() >= cfg.budget {
                return PAUSED;
            }
            let status = host(ESTIMATE, trial_time, state.dt, iterate.as_ptr(),
                             scratch.as_mut_ptr());
            if status > 1 {
                return HOST_ERROR;
            }
            if status == 0 && scratch.iter().all(|number| number.is_finite()) {
                let lte = max_delta(&iterate[..cfg.nodes], &scratch[..cfg.nodes]) / 3.0;
                let scale = iterate[..cfg.nodes].iter().map(|v| v.abs()).fold(0.0, f64::max);
                let tol = cfg.tol_abs + cfg.tol_rel * (scale + 1e-12);
                if lte > tol && retry(state, cfg.dt_min) {
                    continue;
                }
                if lte < tol / 4.0 {
                    state.dt = (state.dt * 1.5).min(cfg.dt_max);
                }
            }
        }
        if host(ACCEPT, trial_time, trial_dt, iterate.as_ptr(), scratch.as_mut_ptr()) != 0 {
            return HOST_ERROR;
        }
        x.copy_from_slice(iterate);
        elapsed += trial_dt;
        state.time = trial_time;
        steps += 1;
        state.phase = START;
    }
    COMPLETE
}
