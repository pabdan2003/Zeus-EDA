use crate::fourier::Sample;
use std::slice;

#[repr(C)]
struct Event {
    time: f64,
    value: u32,
    kind: u8,
    status: u8,
}

fn edges(samples: &[Sample], threshold: f64) -> impl Iterator<Item = (f64, bool)> + '_ {
    samples.windows(2).filter_map(move |pair| {
        let level = pair[1].value >= threshold;
        if (pair[0].value >= threshold) == level {
            return None;
        }
        let offset = (threshold - pair[0].value) / (pair[1].value - pair[0].value);
        Some((pair[0].time + offset * (pair[1].time - pair[0].time), level))
    })
}

fn i2c(clock: &[Sample], data: &[Sample], threshold: f64, start: f64, end: f64) -> Vec<Event> {
    let mut scl_events = edges(clock, threshold).peekable();
    let mut sda_events = edges(data, threshold).peekable();
    let mut scl = clock[0].value >= threshold;
    let mut sda = data[0].value >= threshold;
    let (mut active, mut pending, mut bits, mut byte) = (false, None, 0u8, 0u32);
    let (mut address, mut ten_low, mut previous_ten) = (true, None, None);
    let mut events = Vec::new();
    while let Some(time) = scl_events
        .peek()
        .map(|e| e.0)
        .into_iter()
        .chain(sda_events.peek().map(|e| e.0))
        .min_by(f64::total_cmp)
    {
        if time > end {
            break;
        }
        let next_scl = scl_events.next_if(|e| e.0 == time).map(|e| e.1);
        let next_sda = sda_events.next_if(|e| e.0 == time).map(|e| e.1);
        if time < start {
            scl = next_scl.unwrap_or(scl);
            sda = next_sda.unwrap_or(sda);
            continue;
        }
        if let Some(level) = next_sda {
            if scl && next_scl.is_none() {
                if active && (bits != 0 || ten_low.is_some()) {
                    events.push(Event {
                        time,
                        value: bits.into(),
                        kind: 7,
                        status: 0,
                    });
                }
                let kind = if level {
                    2
                } else if active {
                    1
                } else {
                    0
                };
                if !level || active {
                    events.push(Event {
                        time,
                        value: 0,
                        kind,
                        status: 0,
                    });
                }
                active = !level;
                if level {
                    previous_ten = None;
                }
                pending = None;
                bits = 0;
                byte = 0;
                address = true;
                ten_low = None;
            }
            sda = level;
        }
        if let Some(level) = next_scl {
            scl = level;
            if !active {
                continue;
            }
            if scl {
                if next_sda.is_some() {
                    events.push(Event {
                        time,
                        value: 0,
                        kind: 8,
                        status: 0,
                    });
                }
                pending = Some((time, sda));
            } else if let Some((time, bit)) = pending.take() {
                if bits < 8 {
                    byte = (byte << 1) | u32::from(bit);
                    bits += 1;
                    continue;
                }
                let status = if bit { 2 } else { 1 };
                let (kind, value) = if let Some(high) = ten_low.take() {
                    let complete = high | byte;
                    if !bit {
                        previous_ten = Some(complete);
                    }
                    (3, complete)
                } else if address && byte & 0xf8 == 0xf0 {
                    let high = (byte & 6) << 7;
                    if byte & 1 == 0 {
                        if !bit {
                            ten_low = Some(high);
                        }
                        (5, byte)
                    } else if let Some(previous) =
                        previous_ten.filter(|previous| previous & 0x300 == high)
                    {
                        (4, previous)
                    } else {
                        (5, byte)
                    }
                } else if address {
                    (3 + (byte & 1) as u8, byte >> 1)
                } else {
                    (6, byte)
                };
                events.push(Event {
                    time,
                    value,
                    kind,
                    status,
                });
                address = false;
                bits = 0;
                byte = 0;
            }
        }
    }
    if active && (bits != 0 || pending.is_some() || ten_low.is_some()) {
        events.push(Event {
            time: end,
            value: u32::from(bits),
            kind: 7,
            status: 0,
        });
    } else if active {
        events.push(Event {
            time: end,
            value: 0,
            kind: 9,
            status: 0,
        });
    }
    events
}

fn spi(
    clock: &[Sample],
    data: &[Sample],
    threshold: f64,
    start: f64,
    end: f64,
    mode: u8,
    width: u8,
    lsb_first: bool,
) -> Vec<Event> {
    let sample_high = mode == 0 || mode == 3;
    let mut data_edges = edges(data, threshold).peekable();
    let mut level = data[0].value >= threshold;
    let (mut used, mut word, mut flags) = (0, 0u32, 0u8);
    let mut events = Vec::new();
    for (time, edge) in edges(clock, threshold) {
        if time < start || edge != sample_high {
            continue;
        }
        if time > end {
            break;
        }
        while let Some((_, value)) = data_edges.next_if(|e| e.0 < time) {
            level = value;
        }
        if let Some((_, value)) = data_edges.next_if(|e| e.0 == time) {
            flags = 1;
            level = value;
        }
        word = if lsb_first {
            word | (u32::from(level) << used)
        } else {
            (word << 1) | u32::from(level)
        };
        used += 1;
        if used == width {
            events.push(Event {
                time,
                value: word,
                kind: 10,
                status: flags,
            });
            (used, word, flags) = (0, 0, 0);
        }
    }
    if used > 0 {
        events.push(Event {
            time: end,
            value: u32::from(used),
            kind: 7,
            status: flags,
        });
    }
    events
}

/// # Safety
/// Each input points to the indicated number of samples. The output is owned by the caller.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn nodalab_serial_bus_v1(
    clock: *const Sample,
    clocks: usize,
    data: *const Sample,
    samples: usize,
    threshold: f64,
    protocol: u8,
    mode: u8,
    width: u8,
    lsb_first: bool,
    output: *mut u8,
    capacity: usize,
) -> isize {
    let max = isize::MAX as usize / std::mem::size_of::<Sample>();
    if clocks < 2
        || samples < 2
        || clocks > max
        || samples > max
        || clock.is_null()
        || data.is_null()
        || !threshold.is_finite()
        || protocol > 1
        || (protocol == 1 && (mode > 3 || !(4..=32).contains(&width)))
    {
        return -1;
    }
    let (clock, data) = unsafe {
        (
            slice::from_raw_parts(clock, clocks),
            slice::from_raw_parts(data, samples),
        )
    };
    for trace in [clock, data] {
        if trace
            .iter()
            .any(|s| !s.time.is_finite() || !s.value.is_finite())
            || trace.windows(2).any(|p| p[0].time > p[1].time)
        {
            return -1;
        }
    }
    let start = clock[0].time.max(data[0].time);
    let end = clock[clocks - 1].time.min(data[samples - 1].time);
    if start >= end {
        return -2;
    }
    let events = if protocol == 0 {
        i2c(clock, data, threshold, start, end)
    } else {
        spi(clock, data, threshold, start, end, mode, width, lsb_first)
    };
    let Ok(result) = serde_json::to_vec(
        &events
            .into_iter()
            .map(|e| (e.time, e.value, e.kind, e.status))
            .collect::<Vec<_>>(),
    ) else {
        return -1;
    };
    if !output.is_null() && capacity >= result.len() {
        unsafe {
            output.copy_from_nonoverlapping(result.as_ptr(), result.len());
        }
    }
    result.len() as isize
}

#[repr(C)]
pub struct SpiCapture {
    samples: *const Sample,
    count: usize,
}

#[derive(serde::Serialize)]
struct SpiEvent {
    time: f64,
    frame: usize,
    kind: &'static str,
    mosi: u32,
    miso: u32,
    bits: u8,
    ambiguous: bool,
}

/// # Safety
/// Four trace descriptors in SCK, MOSI, MISO, CS order. Buffers belong to the caller.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn nodalab_spi_full_v1(
    captures: *const SpiCapture,
    threshold: f64,
    mode: u8,
    width: u8,
    lsb_first: bool,
    active_high: bool,
    output: *mut u8,
    capacity: usize,
) -> isize {
    if captures.is_null() || !threshold.is_finite() || mode > 3 || !(4..=32).contains(&width) {
        return -1;
    }
    let descriptors = unsafe { slice::from_raw_parts(captures, 4) };
    let mut traces = Vec::with_capacity(4);
    for descriptor in descriptors {
        if descriptor.samples.is_null()
            || descriptor.count < 2
            || descriptor.count > isize::MAX as usize / std::mem::size_of::<Sample>()
        {
            return -1;
        }
        let trace = unsafe { slice::from_raw_parts(descriptor.samples, descriptor.count) };
        if trace
            .iter()
            .any(|s| !s.time.is_finite() || !s.value.is_finite())
            || trace.windows(2).any(|p| p[0].time > p[1].time)
        {
            return -1;
        }
        traces.push(trace);
    }
    let start = traces
        .iter()
        .map(|t| t[0].time)
        .fold(f64::NEG_INFINITY, f64::max);
    let end = traces
        .iter()
        .map(|t| t[t.len() - 1].time)
        .fold(f64::INFINITY, f64::min);
    if start >= end {
        return -2;
    }

    let levels: Vec<_> = traces
        .iter()
        .map(|trace| edges(trace, threshold).collect::<Vec<_>>())
        .collect();
    let at = |index: usize, time: f64| {
        let preceding = levels[index].partition_point(|e| e.0 <= time);
        if preceding == 0 {
            (traces[index][0].value >= threshold, false)
        } else {
            let edge = levels[index][preceding - 1];
            (edge.1, edge.0 == time)
        }
    };

    let mut clocks = levels[0]
        .iter()
        .filter(|edge| edge.0 >= start && edge.0 <= end && edge.1 == (mode == 0 || mode == 3))
        .peekable();
    let mut selects = levels[3]
        .iter()
        .filter(|edge| edge.0 >= start && edge.0 <= end)
        .peekable();
    let mut events = Vec::new();
    let (mut frame, mut active) = (0, false);
    let (mut mosi, mut miso, mut bits, mut ambiguous) = (0u32, 0u32, 0u8, false);
    if at(3, start).0 == active_high && !at(3, start).1 {
        events.push(SpiEvent {
            time: start,
            frame,
            kind: "capture_starts_selected",
            mosi: 0,
            miso: 0,
            bits: 0,
            ambiguous: false,
        });
    }
    while clocks.peek().is_some() || selects.peek().is_some() {
        if let Some(cs) = selects.peek().copied() {
            if clocks.peek().is_none_or(|sck| cs.0 <= sck.0) {
                selects.next();
                let selecting = cs.1 == active_high;
                if selecting {
                    frame += 1;
                }
                if selecting || active {
                    events.push(SpiEvent {
                        time: cs.0,
                        frame,
                        kind: if selecting {
                            "select"
                        } else if bits > 0 {
                            "partial"
                        } else {
                            "release"
                        },
                        mosi,
                        miso,
                        bits,
                        ambiguous,
                    });
                }
                active = selecting;
                (mosi, miso, bits, ambiguous) = (0, 0, 0, false);
                continue;
            }
        }
        let Some(&(time, _)) = clocks.next() else {
            break;
        };
        if !active {
            continue;
        }
        let (out, out_edge) = at(1, time);
        let (input, in_edge) = at(2, time);
        ambiguous |= out_edge || in_edge || at(3, time).1;
        let insert = |word, bit| {
            if lsb_first {
                word | (u32::from(bit) << bits)
            } else {
                (word << 1) | u32::from(bit)
            }
        };
        mosi = insert(mosi, out);
        miso = insert(miso, input);
        bits += 1;
        if bits == width {
            events.push(SpiEvent {
                time,
                frame,
                kind: "word",
                mosi,
                miso,
                bits,
                ambiguous,
            });
            (mosi, miso, bits, ambiguous) = (0, 0, 0, false);
        }
    }
    if active {
        events.push(SpiEvent {
            time: end,
            frame,
            kind: "capture_ends_selected",
            mosi,
            miso,
            bits,
            ambiguous,
        });
    }
    let Ok(bytes) = serde_json::to_vec(&events) else {
        return -1;
    };
    if !output.is_null() && capacity >= bytes.len() {
        unsafe {
            output.copy_from_nonoverlapping(bytes.as_ptr(), bytes.len());
        }
    }
    bytes.len() as isize
}
