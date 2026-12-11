use std::slice;

type Host = extern "C" fn(*const f64, *mut f64) -> u8;

fn norm(values: impl Iterator<Item = f64>) -> f64 {
    values.map(|x| x * x).sum::<f64>().sqrt()
}

/// # Safety
/// The host owns `size` writable entries at `solution`, with `nodes <= size`.
/// Callback pointers may be used for the duration of the call only.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn nodalab_run_dc_v1(
    size: usize,
    nodes: usize,
    limit: usize,
    tol: f64,
    solution: *mut f64,
    iterations: *mut usize,
    host: Host,
) -> u8 {
    // SAFETY: The caller provides both buffers with the documented sizes.
    let (x, iterations) = unsafe { (slice::from_raw_parts_mut(solution, size), &mut *iterations) };
    let mut candidate = vec![0.0; size];
    let mut delta = vec![0.0; size];
    for iteration in 0..limit {
        let status = host(x.as_ptr(), candidate.as_mut_ptr());
        if status != 0 {
            return status;
        }
        for ((d, rhs), v) in delta.iter_mut().zip(&candidate).zip(x.iter()) {
            *d = rhs - v;
        }
        let reference = norm(delta[..nodes].iter().copied());
        let mut step = 1.0;
        for _ in 0..8 {
            let change = norm(
                x[..nodes]
                    .iter()
                    .zip(&delta)
                    .map(|(v, d)| (v + step * d) - v),
            );
            if change <= reference * 2.0 + 1e-12 {
                break;
            }
            step *= 0.5;
        }
        for (v, d) in x.iter_mut().zip(&delta) {
            *v += step * d;
        }
        *iterations = iteration + 1;
        if norm(delta[..nodes].iter().map(|d| step * d)) < tol {
            return 0;
        }
    }
    3
}

type RampHost = extern "C" fn(f64, *const f64, *mut f64) -> u8;

/// # Safety
/// The host owns n writable entries in solution and uses callback buffers
/// within the callback only.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn nodalab_run_ramp_v1(
    n: usize,
    steps: usize,
    solution: *mut f64,
    host: RampHost,
) -> u8 {
    let x = unsafe { slice::from_raw_parts_mut(solution, n) };
    let mut trial = vec![0.0; n];
    for step in 1..=steps {
        let status = host(step as f64 / steps as f64, x.as_ptr(), trial.as_mut_ptr());
        if status != 0 {
            return status;
        }
        if !trial.iter().all(|value| value.is_finite()) {
            break;
        }
        x.copy_from_slice(&trial);
    }
    0
}

type SweepPoint = extern "C" fn(f64, usize) -> u8;

/// Runs the sweep without rounding drift or dropping the stop value.
/// The host returns a nonzero status to stop at the current point.
#[unsafe(no_mangle)]
pub extern "C" fn nodalab_run_dc_sweep_v1(
    start: f64,
    stop: f64,
    count: usize,
    point: SweepPoint,
) -> u8 {
    if !start.is_finite() || !stop.is_finite() || start == stop || !(2..=10_001).contains(&count) {
        return 1;
    }
    for index in 0..count {
        let alpha = index as f64 / (count - 1) as f64;
        let value = if index == 0 {
            start
        } else if index == count - 1 {
            stop
        } else {
            (1.0 - alpha) * start + alpha * stop
        };
        let status = point(value, index);
        if status != 0 {
            return status;
        }
    }
    0
}
