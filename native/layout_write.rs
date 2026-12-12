//! Emit new mask elements and patch coordinates in existing GDSII streams.
//! Preserve records not represented by the drawing editor, including properties and text.
use serde::Deserialize;
use std::collections::BTreeMap;

#[derive(Deserialize)]
struct Shape {
    xy: Vec<[i32; 2]>,
    layer: Option<[u16; 2]>,
    label: Option<String>,
    width: Option<i32>,
    #[serde(rename = "ref")]
    reference: Option<String>,
    original: Option<usize>,
    #[serde(default)]
    cap: u16,
    #[serde(default)]
    extensions: [i32; 2],
}

#[derive(Deserialize)]
struct Design {
    cells: BTreeMap<String, Vec<Shape>>,
    timestamp: [u16; 6],
}

fn record(out: &mut Vec<u8>, tag: u8, dtype: u8, payload: &[u8]) -> Result<(), ()> {
    let size = u16::try_from(payload.len() + 4).map_err(|_| ())?;
    if size % 2 != 0 || out.len() + usize::from(size) > 64 * 1024 * 1024 {
        return Err(());
    }
    out.extend(size.to_be_bytes());
    out.extend([tag, dtype]);
    out.extend(payload);
    Ok(())
}

fn name(out: &mut Vec<u8>, tag: u8, text: &str) -> Result<(), ()> {
    if text.is_empty() || text.len() > 32 || !text.bytes().all(|c| c.is_ascii_graphic()) {
        return Err(());
    }
    let mut bytes = text.as_bytes().to_vec();
    if bytes.len() % 2 == 1 {
        bytes.push(0);
    }
    record(out, tag, 6, &bytes)
}

fn coordinates(out: &mut Vec<u8>, points: &[[i32; 2]]) -> Result<(), ()> {
    if points.is_empty() || points.len() > 8191 {
        return Err(());
    }
    let payload: Vec<_> = points
        .iter()
        .flatten()
        .flat_map(|v| v.to_be_bytes())
        .collect();
    record(out, 16, 3, &payload)
}

fn append(out: &mut Vec<u8>, shapes: &[Shape]) -> Result<(), ()> {
    for shape in shapes.iter().filter(|s| s.original.is_none()) {
        let xy = &shape.xy;
        if shape.label.is_some() {
            if xy.len() != 1 {
                return Err(());
            }
            let [layer, texttype] = shape.layer.ok_or(())?;
            record(out, 12, 0, &[])?;
            record(out, 13, 2, &layer.to_be_bytes())?;
            record(out, 22, 2, &texttype.to_be_bytes())?;
        } else if let Some(target) = &shape.reference {
            if xy.len() != 1 {
                return Err(());
            }
            record(out, 10, 0, &[])?;
            name(out, 18, target)?;
        } else {
            let [layer, datatype] = shape.layer.ok_or(())?;
            let path = shape.width.is_some();
            if (path && xy.len() < 2) || (!path && (xy.len() < 4 || xy.first() != xy.last())) {
                return Err(());
            }
            record(out, if path { 9 } else { 8 }, 0, &[])?;
            record(out, 13, 2, &layer.to_be_bytes())?;
            record(out, 14, 2, &datatype.to_be_bytes())?;
            if let Some(width) = shape.width {
                if width <= 0 {
                    return Err(());
                }
                if shape.cap != 0 {
                    record(out, 33, 2, &shape.cap.to_be_bytes())?;
                }
                record(out, 15, 3, &width.to_be_bytes())?;
                if shape.cap == 4 {
                    record(out, 48, 3, &shape.extensions[0].to_be_bytes())?;
                    record(out, 49, 3, &shape.extensions[1].to_be_bytes())?;
                }
            }
        }
        coordinates(out, xy)?;
        if let Some(label) = &shape.label {
            name(out, 25, label)?;
        }
        record(out, 17, 0, &[])?;
    }
    Ok(())
}

pub fn write(data: &[u8]) -> Result<Vec<u8>, ()> {
    let size = u32::from_be_bytes(data.get(..4).ok_or(())?.try_into().map_err(|_| ())?) as usize;
    let mut input = data.get(4..4 + size).ok_or(())?;
    let mut design: Design = serde_json::from_slice(&data[4 + size..]).map_err(|_| ())?;
    let date: Vec<_> = design
        .timestamp
        .repeat(2)
        .iter()
        .flat_map(|v| v.to_be_bytes())
        .collect();
    let mut out = Vec::new();
    if input.is_empty() {
        record(&mut out, 0, 2, &600u16.to_be_bytes())?;
        record(&mut out, 1, 2, &date)?;
        name(&mut out, 2, "NODALAB")?;
        // 0.001 user units and 1 nm per DBU in GDSII base-16 real encoding.
        record(
            &mut out,
            3,
            5,
            &[
                0x3e, 0x41, 0x89, 0x37, 0x4b, 0xc6, 0xa7, 0xf0, 0x39, 0x44, 0xb8, 0x2f, 0xa0, 0x9b,
                0x5a, 0x54,
            ],
        )?;
    } else {
        let mut current = None;
        let mut index = 0;
        let mut edits = BTreeMap::new();
        let mut active = None;
        let mut skip = false;
        loop {
            let [hi, lo, tag, _, ..] = input else {
                return Err(());
            };
            let len = u16::from_be_bytes([*hi, *lo]) as usize;
            if len < 4 || len > input.len() {
                return Err(());
            }
            let bytes = &input[..len];
            input = &input[len..];
            match *tag {
                4 => break,
                6 => {
                    let text = std::str::from_utf8(&bytes[4..])
                        .map_err(|_| ())?
                        .trim_end_matches('\0');
                    let shapes = design.cells.remove(text).ok_or(())?;
                    index = 0;
                    for (i, s) in shapes.iter().enumerate() {
                        if let Some(id) = s.original {
                            edits.insert(id, i);
                        }
                    }
                    current = Some(shapes);
                }
                7 => {
                    if !edits.is_empty() {
                        return Err(());
                    }
                    append(&mut out, &current.take().ok_or(())?)?;
                }
                8..=12 | 45 => {
                    active = edits.remove(&index);
                    skip = active.is_none();
                    index += 1;
                }
                13 | 14 | 22 | 46 if active.is_some() => {
                    let shape = &current.as_ref().ok_or(())?[active.ok_or(())?];
                    let pair = shape.layer.ok_or(())?;
                    record(
                        &mut out,
                        *tag,
                        2,
                        &pair[usize::from(*tag != 13)].to_be_bytes(),
                    )?;
                    continue;
                }
                15 if active.is_some()
                    && current.as_ref().ok_or(())?[active.ok_or(())?]
                        .label
                        .is_none() =>
                {
                    let shape = &current.as_ref().ok_or(())?[active.ok_or(())?];
                    record(&mut out, 15, 3, &shape.width.ok_or(())?.to_be_bytes())?;
                    continue;
                }
                16 if active.is_some() => {
                    let shape = &current.as_ref().ok_or(())?[active.ok_or(())?];
                    coordinates(&mut out, &shape.xy)?;
                    continue;
                }
                17 => {
                    active = None;
                    if skip {
                        skip = false;
                        continue;
                    }
                }
                _ => (),
            }
            if !skip {
                out.extend(bytes);
            }
        }
    }
    for (cell, shapes) in design.cells {
        record(&mut out, 5, 2, &date)?;
        name(&mut out, 6, &cell)?;
        append(&mut out, &shapes)?;
        record(&mut out, 7, 0, &[])?;
    }
    record(&mut out, 4, 0, &[])?;
    Ok(out)
}
