use std::{collections::HashMap, slice};

const MISSING: u32 = u32::MAX;
const STIMULUS: u32 = u32::MAX;
const CLOCK: u32 = u32::MAX - 1;
const UNSET: u8 = 2;

#[repr(C)]
#[derive(Clone, Copy)]
pub struct Event {
    time: f64,
    net: u32,
    source: u32,
    value: u8,
}

#[repr(C)]
#[derive(Clone, Copy)]
pub struct Sample {
    time: f64,
    value: u8,
}

#[derive(Default)]
struct Trace {
    samples: Vec<Sample>,
    unsorted: bool,
}

#[derive(Default)]
struct Queue(Vec<Event>);

impl Queue {
    // Keep the established heap tie order: insertion compares times only;
    // extraction picks the right child on equal timestamps, as heapq does.
    fn push(&mut self, event: Event) {
        let mut position = self.0.len();
        self.0.push(event);
        while position > 0 {
            let parent = (position - 1) / 2;
            if self.0[parent].time <= event.time {
                break;
            }
            self.0[position] = self.0[parent];
            position = parent;
        }
        self.0[position] = event;
    }

    fn pop(&mut self) -> Option<Event> {
        let last = self.0.pop()?;
        if self.0.is_empty() {
            return Some(last);
        }
        let first = self.0[0];
        let mut position = 0;
        while 2 * position + 1 < self.0.len() {
            let left = 2 * position + 1;
            let right = left + 1;
            let child = if right < self.0.len() && self.0[left].time >= self.0[right].time {
                right
            } else {
                left
            };
            self.0[position] = self.0[child];
            position = child;
        }
        while position > 0 {
            let parent = (position - 1) / 2;
            if self.0[parent].time <= last.time {
                break;
            }
            self.0[position] = self.0[parent];
            position = parent;
        }
        self.0[position] = last;
        Some(first)
    }
}

enum Model {
    Gate { operation: u32, inverted: Vec<u8> },
    Timer,
    Tristate { active_high: bool },
    Dff { async_controls: bool },
    Srff,
    Jkff,
    Tff,
    Shift { right: bool, bits: Vec<u8> },
    Counter { bits: Vec<u8> },
    Mux { data_width: usize },
    Demux,
    Rom { words: HashMap<Vec<u8>, Vec<u8>> },
    Ram { address_width: usize, words: HashMap<Vec<u8>, Vec<u8>> },
}

struct Device {
    model: Model,
    pins: Vec<u32>,
    outputs: Vec<u32>,
    delay: f64,
    q: u8,
    last_clock: u8,
}

fn level(levels: &[u8], net: u32, default: u8) -> u8 {
    if net == MISSING || levels[net as usize] == UNSET { default } else { levels[net as usize] }
}

fn index(levels: &[u8], nets: &[u32]) -> usize {
    let mut result = 0;
    for (bit, &net) in nets.iter().enumerate() {
        if level(levels, net, 0) != 0 {
            if bit >= usize::BITS as usize {
                return usize::MAX;
            }
            result |= 1usize << bit;
        }
    }
    result
}

impl Device {
    fn reset(&mut self) {
        self.q = 0;
        self.last_clock = 0;
        match &mut self.model {
            Model::Shift { bits, .. } | Model::Counter { bits } => bits.fill(0),
            Model::Ram { words, .. } => words.clear(),
            _ => {}
        }
    }

    fn propagate(&mut self, levels: &[u8], time: f64, source: u32, queue: &mut Queue) {
        let at = time + self.delay;
        let pins = &self.pins;
        let outputs = &self.outputs;
        let input = |i: usize| level(levels, pins[i], 0);
        let default = |i: usize, value| level(levels, pins[i], value);
        let mut emit = |output: usize, value| {
            if let Some(&net) = outputs.get(output).filter(|net| **net != MISSING) {
                queue.push(Event { time: at, net, source, value });
            }
        };
        let mut emit_q = |q| { emit(0, q); emit(1, 1 - q); };
        match &mut self.model {
            Model::Gate { operation, inverted } => {
                let mut values = pins.iter().enumerate()
                    .map(|(i, &pin)| level(levels, pin, 0) ^ inverted.get(i).copied().unwrap_or(0));
                let out = match operation {
                    0 => u8::from(values.all(|v| v != 0)),
                    1 => u8::from(values.any(|v| v != 0)),
                    2 => u8::from(!values.all(|v| v != 0)),
                    3 => u8::from(!values.any(|v| v != 0)),
                    4 => values.fold(0, |a, b| a ^ b),
                    5 => values.fold(1, |a, b| a ^ b),
                    6 => values.next().unwrap_or(0),
                    _ => 1 - values.next().unwrap_or(0),
                };
                emit(0, out);
            }
            Model::Timer => {
                if default(2, 1) == 0 || input(4) == 1 {
                    self.q = 0;
                } else if default(1, 1) == 0 {
                    self.q = 1;
                }
                emit_q(self.q);
            }
            Model::Tristate { active_high } => {
                emit(0, if (input(1) == 1) == *active_high { input(0) } else { 0 });
            }
            Model::Dff { async_controls } => {
                let clk = input(1);
                let rising = clk == 1 && self.last_clock == 0;
                if rising || (*async_controls && (input(2) == 1 || input(3) == 1)) {
                    self.q = if input(2) == 1 { 0 } else if input(3) == 1 { 1 } else { input(0) };
                }
                if rising || *async_controls { emit_q(self.q); }
                self.last_clock = clk;
            }
            Model::Srff => {
                if input(1) == 1 { self.q = 0; } else if input(0) == 1 { self.q = 1; }
                emit_q(self.q);
            }
            Model::Jkff => {
                let clk = input(2);
                if input(3) == 1 {
                    self.q = 0;
                } else if input(4) == 1 {
                    self.q = 1;
                } else if clk == 1 && self.last_clock == 0 {
                    match (input(0), input(1)) {
                        (0, 1) => self.q = 0,
                        (1, 0) => self.q = 1,
                        (1, 1) => self.q ^= 1,
                        _ => {}
                    }
                }
                emit_q(self.q);
                self.last_clock = clk;
            }
            Model::Tff => {
                let clk = input(1);
                if input(2) == 1 {
                    self.q = 0;
                } else if input(3) == 1 {
                    self.q = 1;
                } else if clk == 1 && self.last_clock == 0 {
                    self.q ^= input(0);
                }
                emit_q(self.q);
                self.last_clock = clk;
            }
            Model::Shift { right, bits } => {
                let clk = input(1);
                if clk == 1 && self.last_clock == 0 {
                    if input(2) == 1 {
                        for (i, bit) in bits.iter_mut().enumerate() { *bit = input(i + 3); }
                    } else if !bits.is_empty() {
                        let last = bits.len() - 1;
                        if *right {
                            bits.rotate_right(1);
                            bits[0] = input(0);
                        } else {
                            bits.rotate_left(1);
                            bits[last] = input(0);
                        }
                    }
                    for (i, &bit) in bits.iter().enumerate() { emit(i, bit); }
                }
                self.last_clock = clk;
            }
            Model::Counter { bits } => {
                let clk = input(0);
                if clk == 1 && self.last_clock == 0 {
                    let enabled = default(1, 1) == 1;
                    if input(2) == 1 {
                        bits.fill(0);
                    } else if enabled {
                        for bit in bits.iter_mut() {
                            *bit ^= 1;
                            if *bit == 1 { break; }
                        }
                    }
                    for (i, &bit) in bits.iter().enumerate() { emit(i, bit); }
                    emit(bits.len(), u8::from(enabled && bits.iter().all(|bit| *bit == 1)));
                }
                self.last_clock = clk;
            }
            Model::Mux { data_width } => {
                let selected = index(levels, &pins[*data_width..]).min(*data_width - 1);
                emit(0, input(selected));
            }
            Model::Demux => {
                let selected = index(levels, &pins[1..]);
                for i in 0..outputs.len() { emit(i, if i == selected { input(0) } else { 0 }); }
            }
            Model::Rom { words } => {
                let address: Vec<_> = pins.iter().map(|&pin| level(levels, pin, 0)).collect();
                let word = words.get(&address);
                for i in 0..outputs.len() { emit(i, word.map_or(0, |word| word[i])); }
            }
            Model::Ram { address_width, words } => {
                let address: Vec<_> = pins[..*address_width].iter()
                    .map(|&pin| level(levels, pin, 0)).collect();
                let clk = input(pins.len() - 2);
                if clk == 1 && self.last_clock == 0 && input(pins.len() - 1) == 1 {
                    let mut data: Vec<_> = pins[*address_width..pins.len()-2].iter().take(outputs.len())
                        .map(|&pin| level(levels, pin, 0)).collect();
                    data.resize(outputs.len(), 0);
                    words.insert(address.clone(), data);
                }
                let word = words.get(&address);
                for i in 0..outputs.len() { emit(i, word.map_or(0, |word| word[i])); }
                self.last_clock = clk;
            }
        }
    }
}

struct Clock {
    net: u32,
    period: f64,
    duty: f64,
    stop: f64,
}

#[derive(Default)]
pub struct Digital {
    queue: Queue,
    clocks: Vec<Clock>,
    devices: Vec<Device>,
    listeners: Vec<Vec<u32>>,
    levels: Vec<u8>,
    history: Vec<Trace>,
    seen: Vec<u32>,
    events: Vec<Event>,
    transition_count: usize,
    live_time: Option<f64>,
}

impl Digital {
    fn ensure_net(&mut self, net: u32) {
        if net == MISSING || (net as usize) < self.levels.len() {
            return;
        }
        let size = net as usize + 1;
        self.levels.resize(size, UNSET);
        self.listeners.resize_with(size, Vec::new);
        self.history.resize_with(size, Trace::default);
    }

    fn run(&mut self, until: f64, capture: bool) -> usize {
        self.events = Vec::new();
        for clock in self.clocks.drain(..) {
            let mut time = 0.0;
            let mut value = 1;
            let stop = until.min(clock.stop);
            let high = clock.period * clock.duty;
            let low = clock.period - high;
            while time <= stop {
                self.queue.push(Event { time, net: clock.net, source: CLOCK, value });
                let next = time + if value == 1 { high } else { low };
                if next == time && time + clock.period == time { break; }
                time = next;
                value ^= 1;
            }
        }
        self.dispatch_events(until, capture, true, usize::MAX)
    }

    fn dispatch_events(&mut self, until: f64, capture: bool, record: bool, mut budget: usize) -> usize {
        let mut count = 0;
        while budget > 0 && self.queue.0.first().is_some_and(|event| event.time <= until) {
            let event = self.queue.pop().unwrap();
            budget -= 1;
            if !record { self.live_time = Some(event.time); }
            let net = event.net as usize;
            if self.levels[net] == event.value {
                continue;
            }
            self.levels[net] = event.value;
            if record {
                let trace = &mut self.history[net];
                if trace.samples.is_empty() {
                    self.seen.push(event.net);
                }
                trace.unsorted |= trace.samples.last().is_some_and(|last| last.time > event.time);
                trace.samples.push(Sample { time: event.time, value: event.value });
            }
            if capture { self.events.push(event); }
            count += 1;
            for &listener in &self.listeners[net] {
                self.devices[listener as usize].propagate(
                    &self.levels, event.time, listener, &mut self.queue);
            }
        }
        self.transition_count += count;
        count
    }
}

// Apply external levels together so a rising clock samples the new data.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn nodalab_digital_settle_v1(
    sim: &mut Digital, nets: *const u32, levels: *const u8, count: usize, budget: usize,
) -> bool {
    let nets = unsafe { slice::from_raw_parts(nets, count) };
    let levels = unsafe { slice::from_raw_parts(levels, count) };
    let time = sim.live_time.unwrap_or(0.0);
    let mut dirty = vec![sim.live_time.is_none(); sim.devices.len()];
    sim.live_time = Some(time);
    for (&net, &value) in nets.iter().zip(levels) {
        sim.ensure_net(net);
        let index = net as usize;
        if sim.levels[index] == value { continue; }
        sim.levels[index] = value;
        for &device in &sim.listeners[index] {
            dirty[device as usize] = true;
        }
    }
    for (id, device) in sim.devices.iter_mut().enumerate().filter(|(id, _)| dirty[*id]) {
        device.propagate(&sim.levels, time, id as u32, &mut sim.queue);
    }
    sim.dispatch_events(f64::INFINITY, false, false, budget);
    sim.queue.0.is_empty()
}

// Handles and borrowed pointers are private to the Python adapter. Only the
// owning adapter may mutate the simulator, and it serializes all accesses.
#[unsafe(no_mangle)]
pub extern "C" fn nodalab_digital_new_v1() -> *mut Digital {
    Box::into_raw(Box::default())
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn nodalab_digital_free_v1(sim: *mut Digital) {
    drop(unsafe { Box::from_raw(sim) });
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn nodalab_digital_add_v1(
    sim: &mut Digital, kind: u32, config: u32, delay: f64,
    pins: *const u32, pin_count: usize, outputs: *const u32, output_count: usize,
    listeners: *const u32, listener_count: usize, data: *const u8, data_count: usize,
) -> u32 {
    let (pins, outputs, listeners, data) = unsafe {
        (slice::from_raw_parts(pins, pin_count), slice::from_raw_parts(outputs, output_count),
         slice::from_raw_parts(listeners, listener_count), slice::from_raw_parts(data, data_count))
    };
    let width = config as usize;
    let valid = match kind {
        0..=5 | 18 => true,
        6 | 7 | 17 => !pins.is_empty(),
        8 => pins.len() == 6,
        9 | 11 => pins.len() == 2,
        10 | 13 => pins.len() == 4,
        12 => pins.len() == 5,
        14 => pins.len() == 3 || pins.len() == 3 + outputs.len(),
        15 => pins.len() == 3 && outputs.len() >= width,
        16 => width > 0 && width <= pins.len(),
        19 => pins.len() >= 2 && width <= pins.len() - 2,
        _ => false,
    };
    if !valid {
        return MISSING;
    }
    let model = match kind {
        0..=7 => Model::Gate { operation: kind, inverted: data.to_vec() },
        8 => Model::Timer,
        9 => Model::Tristate { active_high: config != 0 },
        10 => Model::Dff { async_controls: config != 0 },
        11 => Model::Srff,
        12 => Model::Jkff,
        13 => Model::Tff,
        14 => Model::Shift { right: config != 0, bits: vec![0; outputs.len()] },
        15 => Model::Counter { bits: vec![0; width] },
        16 => Model::Mux { data_width: width },
        17 => Model::Demux,
        18 => {
            let mut words = HashMap::new();
            let record = pins.len() + outputs.len();
            if record != 0 {
                for pair in data.chunks_exact(record) {
                    words.insert(pair[..pins.len()].to_vec(), pair[pins.len()..].to_vec());
                }
            }
            Model::Rom { words }
        }
        19 => Model::Ram { address_width: width, words: HashMap::new() },
        _ => return MISSING,
    };
    let id = sim.devices.len() as u32;
    for &net in pins.iter().chain(outputs).chain(listeners) {
        sim.ensure_net(net);
    }
    for &net in listeners {
        sim.listeners[net as usize].push(id);
    }
    sim.devices.push(Device { model, pins: pins.to_vec(), outputs: outputs.to_vec(),
                              delay, q: 0, last_clock: 0 });
    id
}

#[unsafe(no_mangle)]
pub extern "C" fn nodalab_digital_schedule_v1(sim: &mut Digital, net: u32, time: f64, value: u8) {
    sim.ensure_net(net);
    sim.queue.push(Event { net, time, value, source: STIMULUS });
}

#[unsafe(no_mangle)]
pub extern "C" fn nodalab_digital_clock_v1(sim: &mut Digital, net: u32, period: f64, duty: f64, stop: f64) {
    sim.ensure_net(net);
    sim.clocks.push(Clock { net, period, duty, stop });
}

#[unsafe(no_mangle)]
pub extern "C" fn nodalab_digital_run_v1(sim: &mut Digital, until: f64, capture: bool) -> usize {
    sim.run(until, capture)
}

#[unsafe(no_mangle)]
pub extern "C" fn nodalab_digital_events_v1(sim: &Digital) -> *const Event {
    sim.events.as_ptr()
}

#[unsafe(no_mangle)]
pub extern "C" fn nodalab_digital_release_events_v1(sim: &mut Digital) {
    sim.events = Vec::new();
}

#[unsafe(no_mangle)]
pub extern "C" fn nodalab_digital_trace_v1(sim: &Digital, net: u32, length: &mut usize) -> *const Sample {
    let trace = sim.history.get(net as usize);
    *length = trace.map_or(0, |trace| trace.samples.len());
    trace.map_or(std::ptr::null(), |trace| trace.samples.as_ptr())
}

#[unsafe(no_mangle)]
pub extern "C" fn nodalab_digital_seen_v1(sim: &Digital, length: &mut usize) -> *const u32 {
    *length = sim.seen.len();
    sim.seen.as_ptr()
}

#[unsafe(no_mangle)]
pub extern "C" fn nodalab_digital_level_v1(sim: &Digital, net: u32) -> u8 {
    sim.levels.get(net as usize).copied().unwrap_or(UNSET)
}

#[unsafe(no_mangle)]
pub extern "C" fn nodalab_digital_at_v1(sim: &Digital, net: u32, time: f64) -> u8 {
    let Some(trace) = sim.history.get(net as usize) else { return 0; };
    if trace.unsorted {
        return trace.samples.iter().take_while(|sample| sample.time <= time).last()
            .map_or(0, |sample| sample.value);
    }
    let end = trace.samples.partition_point(|sample| sample.time <= time);
    if end == 0 { 0 } else { trace.samples[end - 1].value }
}

#[unsafe(no_mangle)]
pub extern "C" fn nodalab_digital_count_v1(sim: &Digital) -> usize {
    sim.transition_count
}

#[unsafe(no_mangle)]
pub extern "C" fn nodalab_digital_latch_v1(sim: &Digital, component: u32) -> u8 {
    sim.devices.get(component as usize).map_or(0, |device| device.q)
}

#[unsafe(no_mangle)]
pub extern "C" fn nodalab_digital_counter_v1(sim: &Digital, component: u32, length: &mut usize) -> *const u8 {
    if let Some(Device { model: Model::Counter { bits }, .. }) = sim.devices.get(component as usize) {
        *length = bits.len();
        bits.as_ptr()
    } else {
        *length = 0;
        std::ptr::null()
    }
}

#[unsafe(no_mangle)]
pub extern "C" fn nodalab_digital_reset_v1(sim: &mut Digital, preserve: bool) {
    if !preserve { sim.queue.0.clear(); }
    sim.levels.fill(UNSET);
    sim.history.iter_mut().for_each(|trace| *trace = Trace::default());
    sim.events = Vec::new();
    sim.seen.clear();
    sim.transition_count = 0;
    sim.live_time = None;
    sim.devices.iter_mut().for_each(Device::reset);
}
