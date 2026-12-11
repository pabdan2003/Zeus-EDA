use crate::fourier::Sample;
use std::slice;

#[repr(C)]
pub struct Frame {
    start: f64,
    value: u16,
    flags: u16,
}

/// # Safety
/// samples has count entries and output has at least count entries.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn nodalab_decode_uart_v1(
    samples: *const Sample,
    count: usize,
    baud: f64,
    threshold: f64,
    bits: u8,
    parity: u8,
    stops: u8,
    inverted: bool,
    output: *mut Frame,
) -> isize {
    if samples.is_null()
        || output.is_null()
        || count < 2
        || count > (isize::MAX as usize) / std::mem::size_of::<Sample>()
        || !baud.is_finite()
        || baud <= 0.0
        || !threshold.is_finite()
        || !(5..=9).contains(&bits)
        || parity > 2
        || !(1..=2).contains(&stops)
    {
        return -1;
    }
    let samples = unsafe { slice::from_raw_parts(samples, count) };
    if samples
        .iter()
        .any(|s| !s.time.is_finite() || !s.value.is_finite())
        || samples.windows(2).any(|pair| pair[0].time > pair[1].time)
    {
        return -1;
    }
    let bit = 1.0 / baud;
    if !bit.is_finite()
        || samples
            .windows(2)
            .any(|p| p[1].time - p[0].time > bit * 0.25 * (1.0 + 1e-9))
    {
        return -2;
    }
    let high = |value| (value >= threshold) != inverted;
    let transitions: Vec<_> = samples
        .windows(2)
        .filter_map(|pair| {
            let next = high(pair[1].value);
            if high(pair[0].value) == next {
                return None;
            }
            let position = (threshold - pair[0].value) / (pair[1].value - pair[0].value);
            Some((
                pair[0].time + position * (pair[1].time - pair[0].time),
                next,
            ))
        })
        .collect();
    let level_at = |t| {
        let past = transitions.partition_point(|edge| edge.0 <= t);
        if past == 0 {
            high(samples[0].value)
        } else {
            transitions[past - 1].1
        }
    };
    let last = samples[count - 1].time;
    let parity_bits = u8::from(parity != 0);
    let mut next_start = samples[0].time;
    let mut written = 0;
    for (start, rising) in transitions.iter().copied() {
        if rising || start < next_start {
            continue;
        }
        let sample_at = |index: u8| start + (f64::from(index) + 0.5) * bit;
        if sample_at(0) > last || level_at(sample_at(0)) {
            continue;
        }
        let final_index = bits + parity_bits + stops;
        let mut value = 0u16;
        let mut flags = 0u16;
        if sample_at(final_index) > last {
            flags = 4;
        } else {
            for bit_index in 0..bits {
                value |= u16::from(level_at(sample_at(bit_index + 1))) << bit_index;
            }
            if parity != 0 {
                let odd = (value.count_ones() % 2 == 1) ^ level_at(sample_at(bits + 1));
                if odd != (parity == 2) {
                    flags |= 1;
                }
            }
            if ((bits + parity_bits + 1)..=final_index).any(|i| !level_at(sample_at(i))) {
                flags |= 2;
            }
        }
        unsafe {
            output.add(written).write(Frame {
                start,
                value,
                flags,
            })
        };
        written += 1;
        if flags == 4 {
            break;
        }
        next_start = sample_at(final_index);
    }
    written as isize
}
