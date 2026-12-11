/// # Safety
/// output has two doubles, the absolute simulated time and the latest step.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn nodalab_firmware_clock_v1(
    hz: u32,
    before: u64,
    after: u64,
    output: *mut f64,
) -> bool {
    if output.is_null() || hz == 0 || after <= before || after > (1 << 53) {
        return false;
    }
    unsafe {
        *output = after as f64 / f64::from(hz);
        *output.add(1) = (after - before) as f64 / f64::from(hz);
    }
    true
}

/// Quantize the end of an instruction upward to the RTL clock's picosecond grid.
#[unsafe(no_mangle)]
pub extern "C" fn nodalab_firmware_picoseconds_v1(hz: u32, cycles: u64) -> u64 {
    if hz == 0 || cycles == 0 {
        return 0;
    }
    let ticks = (u128::from(cycles) * 1_000_000_000_000).div_ceil(u128::from(hz));
    if ticks >= (1 << 53) { 0 } else { ticks as u64 }
}
