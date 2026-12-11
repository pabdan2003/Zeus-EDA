use serde::Serialize;
use serde_json::{Value, json};
use std::collections::{BTreeMap, BTreeSet, HashMap, VecDeque};
use std::slice;

#[derive(Serialize)]
struct Signal {
    names: Vec<String>,
    width: usize,
    transitions: Vec<(u64, String)>,
}

fn vcd(bytes: &[u8]) -> Result<Value, String> {
    let text = std::str::from_utf8(bytes).map_err(|_| "VCD is not UTF-8 text")?;
    let mut tokens = text.trim_start_matches('\u{feff}').split_ascii_whitespace();
    let mut scopes = Vec::new();
    let mut signals: BTreeMap<&str, Signal> = BTreeMap::new();
    let mut seconds = None;
    let mut time = 0u64;
    let mut ready = false;
    let mut transitions = 0;
    let mut expanded_bytes = 0;
    while let Some(token) = tokens.next() {
        match token {
            "$dumpvars" | "$dumpall" | "$dumpon" | "$dumpoff" | "$end" if ready => {}
            directive if directive.starts_with('$') => {
                let mut fields = Vec::new();
                loop {
                    let field = tokens.next().ok_or("Unterminated VCD directive")?;
                    if field == "$end" {
                        break;
                    }
                    fields.push(field);
                }
                match (directive, fields.as_slice()) {
                    ("$scope", [_, name]) if !ready => scopes.push(*name),
                    ("$upscope", []) if !ready && scopes.pop().is_some() => {}
                    ("$enddefinitions", []) if !ready && scopes.is_empty() => ready = true,
                    ("$timescale", _) if !ready => {
                        let combined = fields.concat();
                        let end = combined
                            .find(|ch: char| !ch.is_ascii_digit())
                            .ok_or("Invalid VCD timescale")?;
                        let scale: f64 = combined[..end]
                            .parse()
                            .map_err(|_| "Invalid VCD timescale")?;
                        if ![1.0, 10.0, 100.0].contains(&scale) {
                            return Err("Invalid VCD timescale".into());
                        }
                        let unit = match &combined[end..] {
                            "s" => 1.0,
                            "ms" => 1e-3,
                            "us" => 1e-6,
                            "ns" => 1e-9,
                            "ps" => 1e-12,
                            "fs" => 1e-15,
                            _ => return Err("Invalid VCD time unit".into()),
                        };
                        seconds = Some(unit * scale);
                    }
                    ("$var", [kind, width, code, name, indices @ ..]) if !ready => {
                        if matches!(*kind, "real" | "realtime" | "string") {
                            continue;
                        }
                        let width = width
                            .parse::<usize>()
                            .ok()
                            .filter(|n| (1..=8192).contains(n))
                            .ok_or("Invalid VCD signal width")?;
                        let path = scopes
                            .iter()
                            .copied()
                            .chain(std::iter::once(*name))
                            .collect::<Vec<_>>()
                            .join(".");
                        let alias = if indices.is_empty() {
                            path
                        } else {
                            format!("{path} {}", indices.join(" "))
                        };
                        let signal = signals.entry(code).or_insert_with(|| Signal {
                            names: Vec::new(),
                            width,
                            transitions: Vec::new(),
                        });
                        if signal.width != width {
                            return Err("Conflicting widths for VCD identifier".into());
                        }
                        signal.names.push(alias);
                    }
                    ("$comment" | "$date" | "$version", _) => {}
                    _ => return Err(format!("Invalid or unsupported VCD directive {directive}")),
                }
            }
            token if ready => {
                if let Some(stamp) = token.strip_prefix('#') {
                    let next = stamp.parse().map_err(|_| "Invalid VCD timestamp")?;
                    if next < time {
                        return Err("VCD timestamps move backwards".into());
                    }
                    time = next;
                    continue;
                }
                let head = token.as_bytes()[0].to_ascii_lowercase();
                let (value, code) = match head {
                    b'r' | b's' => {
                        tokens.next().ok_or("Missing VCD identifier")?;
                        continue;
                    }
                    b'b' => (
                        &token[1..],
                        tokens.next().ok_or("Missing VCD vector identifier")?,
                    ),
                    b'0' | b'1' | b'x' | b'z' => (&token[..1], &token[1..]),
                    _ => return Err(format!("Unsupported VCD value change {token}")),
                };
                let signal = signals
                    .get_mut(code)
                    .ok_or_else(|| format!("Undefined VCD identifier {code}"))?;
                if value.is_empty()
                    || value.len() > signal.width
                    || value.bytes().any(|bit| !b"01xXzZ".contains(&bit))
                {
                    return Err("Invalid VCD logic value".into());
                }
                expanded_bytes += signal.width;
                if expanded_bytes > 32 * 1024 * 1024 {
                    return Err("VCD logic values exceed 32 MiB after expansion".into());
                }
                let value = value.to_ascii_uppercase();
                let pad = match value.as_bytes()[0] {
                    b'X' => 'X',
                    b'Z' => 'Z',
                    _ => '0',
                };
                let value = format!(
                    "{}{value}",
                    pad.to_string().repeat(signal.width - value.len())
                );
                transitions += 1;
                if transitions > 750_000 {
                    return Err("VCD exceeds 750,000 changes".into());
                }
                signal.transitions.push((time, value));
            }
            _ => return Err("VCD value appears before signal definitions".into()),
        }
    }
    if !ready || signals.is_empty() {
        return Err("VCD has no complete logic signal declarations".into());
    }
    Ok(
        json!({"seconds_per_tick": seconds.ok_or("VCD is missing its timescale")?,
              "end_tick": time, "signals": signals.into_values().collect::<Vec<_>>() }),
    )
}

#[derive(Default)]
struct Cell {
    name: String,
    layers: BTreeMap<(u16, u16), usize>,
    references: BTreeMap<String, usize>,
}

#[derive(Default)]
struct Element {
    kind: u8,
    layer: Option<u16>,
    datatype: u16,
    name: Option<String>,
    xy: bool,
    repetitions: usize,
}

fn gds_real(data: &[u8]) -> Result<f64, String> {
    let bits = u64::from_be_bytes(data.try_into().map_err(|_| "Invalid GDSII real")?);
    let fraction = (bits & ((1 << 56) - 1)) as f64 / (1u64 << 56) as f64;
    let sign = if bits >> 63 == 0 { 1.0 } else { -1.0 };
    Ok(sign * fraction * 16_f64.powi(((bits >> 56) & 127) as i32 - 64))
}

fn gds_name(data: &[u8]) -> Result<String, String> {
    let name = data.strip_suffix(&[0]).unwrap_or(data);
    if name.is_empty() || name.iter().any(|c| !(32..127).contains(c)) {
        return Err("Empty or malformed GDSII name".into());
    }
    Ok(String::from_utf8_lossy(name).into_owned())
}

fn gds_short(data: &[u8]) -> Result<u16, String> {
    Ok(u16::from_be_bytes(
        data.try_into()
            .map_err(|_| "Invalid GDSII layer or datatype")?,
    ))
}

fn gds(mut bytes: &[u8]) -> Result<Value, String> {
    let (mut library, mut unit, mut cells, mut cell, mut element, mut complete) = (
        None,
        None,
        BTreeMap::new(),
        None::<Cell>,
        None::<Element>,
        false,
    );
    while !bytes.is_empty() {
        let [hi, lo, record, dtype, ..] = bytes else {
            return Err("Truncated GDSII record header".into());
        };
        let size = u16::from_be_bytes([*hi, *lo]) as usize;
        if size < 4 || size % 2 != 0 || size > bytes.len() {
            return Err("Invalid GDSII record length".into());
        }
        let payload = &bytes[4..size];
        bytes = &bytes[size..];
        match (*record, *dtype) {
            (2, 6) => library = Some(gds_name(payload)?),
            (3, 5) if payload.len() == 16 => {
                let length = gds_real(&payload[8..])?;
                if length <= 0.0 {
                    return Err("Invalid GDSII database unit".into());
                }
                unit = Some(length);
            }
            (4, 0) if cell.is_none() && element.is_none() => {
                complete = true;
                break;
            }
            (5, 2) if cell.is_none() && payload.len() == 24 => cell = Some(Cell::default()),
            (6, 6) => {
                cell.as_mut()
                    .ok_or("GDSII structure name outside cell")?
                    .name = gds_name(payload)?
            }
            (7, 0) if element.is_none() => {
                let cell = cell
                    .take()
                    .ok_or("GDSII structure terminator without cell")?;
                if cell.name.is_empty() || cells.insert(cell.name.clone(), cell).is_some() {
                    return Err("Missing or repeated GDSII structure name".into());
                }
            }
            (8..=12 | 21 | 45, 0) if cell.is_some() && element.is_none() => {
                element = Some(Element {
                    kind: *record,
                    repetitions: 1,
                    ..Element::default()
                })
            }
            (13, 2) => {
                element.as_mut().ok_or("GDSII layer outside element")?.layer =
                    Some(gds_short(payload)?)
            }
            (14 | 22 | 42 | 46, 2) => {
                element
                    .as_mut()
                    .ok_or("GDSII datatype outside element")?
                    .datatype = gds_short(payload)?
            }
            (16, 3) => {
                if payload.is_empty() || payload.len() % 8 != 0 {
                    return Err("Malformed GDSII coordinates".into());
                }
                element
                    .as_mut()
                    .ok_or("GDSII coordinates outside element")?
                    .xy = true;
            }
            (17, 0) => {
                let current = element
                    .take()
                    .ok_or("GDSII element terminator without element")?;
                let cell = cell.as_mut().ok_or("GDSII element outside cell")?;
                if !current.xy {
                    return Err("Missing coordinates in GDSII element".into());
                }
                if matches!(current.kind, 10 | 11) {
                    let target = current.name.ok_or("Missing referenced GDSII cell name")?;
                    let count = cell.references.entry(target).or_default();
                    *count = count
                        .checked_add(current.repetitions)
                        .ok_or("GDSII instance count overflow")?;
                } else {
                    let layer = current.layer.ok_or("Missing layer in GDSII element")?;
                    *cell.layers.entry((layer, current.datatype)).or_default() += 1;
                }
            }
            (18, 6) => {
                element
                    .as_mut()
                    .ok_or("GDSII reference outside element")?
                    .name = Some(gds_name(payload)?)
            }
            (19, 2) if payload.len() == 4 => {
                let count =
                    usize::from(gds_short(&payload[..2])?) * usize::from(gds_short(&payload[2..])?);
                if count == 0 {
                    return Err("Invalid GDSII array size".into());
                }
                element
                    .as_mut()
                    .ok_or("GDSII array outside element")?
                    .repetitions = count;
            }
            _ => {}
        }
    }
    if !complete || cells.is_empty() || bytes.iter().any(|&byte| byte != 0) {
        return Err("Missing GDSII structures or incomplete library".into());
    }
    let mut incoming: HashMap<_, usize> = cells.keys().map(|name| (name.as_str(), 0)).collect();
    let mut missing = BTreeSet::new();
    for cell in cells.values() {
        for target in cell.references.keys() {
            if let Some(count) = incoming.get_mut(target.as_str()) {
                *count += 1;
            } else {
                missing.insert(target.as_str());
            }
        }
    }
    let roots: Vec<_> = cells
        .keys()
        .filter(|name| incoming[name.as_str()] == 0)
        .map(String::as_str)
        .collect();
    let mut pool: VecDeque<_> = roots.iter().copied().collect();
    let mut ordered = 0;
    while let Some(name) = pool.pop_front() {
        ordered += 1;
        for target in cells[name].references.keys() {
            if let Some(count) = incoming.get_mut(target.as_str()) {
                *count -= 1;
                if *count == 0 {
                    pool.push_back(target);
                }
            }
        }
    }
    let cells: Vec<_> = cells.values().map(|cell| json!({"name": cell.name,
        "layers": cell.layers.iter().map(|(&(layer, datatype), &count)| (layer, datatype, count)).collect::<Vec<_>>(),
        "references": cell.references})).collect();
    Ok(
        json!({"library": library.ok_or("Missing GDSII library name")?,
              "dbu_m": unit.ok_or("Missing GDSII database unit")?, "top": roots,
              "missing": missing, "cyclic": ordered != cells.len(), "cells": cells}),
    )
}

/// # Safety
/// The size describes a valid byte buffer. The output is written only if capacity suffices.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn nodalab_inspect_exchange_v1(
    format: u8,
    input: *const u8,
    size: usize,
    output: *mut u8,
    capacity: usize,
) -> isize {
    if input.is_null() || size > 64 * 1024 * 1024 {
        return -1;
    }
    let bytes = unsafe { slice::from_raw_parts(input, size) };
    let result = match format {
        0 => vcd(bytes),
        1 => gds(bytes),
        _ => return -1,
    };
    let Ok(encoded) = serde_json::to_vec(&match result {
        Ok(data) => json!({"data": data}),
        Err(error) => json!({"error": error}),
    }) else {
        return -1;
    };
    if !output.is_null() && capacity >= encoded.len() {
        unsafe {
            output.copy_from_nonoverlapping(encoded.as_ptr(), encoded.len());
        }
    }
    encoded.len() as isize
}
