use std::slice;

type SweepHost = extern "C" fn(f64, *mut f64) -> bool;

/// # Safety
/// frequencies has count entries. output contains count * width * 2 doubles.
/// The host writes one row of interleaved complex values per callback.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn nodalab_run_ac_sweep_v1(
    count: usize, width: usize, frequencies: *const f64,
    output: *mut f64, host: SweepHost,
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
