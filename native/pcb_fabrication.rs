use std::collections::{BTreeMap, BTreeSet};
use std::fmt::Write;
use std::{ptr, slice};

const UNITS_PER_MM: f64 = 1_000_000.0;

#[repr(C)]
#[derive(Clone, Copy)]
pub struct PlotPoint {
    x: f64,
    y: f64,
}

#[repr(C)]
pub struct PlotShape {
    offset: usize,
    count: usize,
    // Zero denotes a filled region. Positive values are round pen diameters.
    width_mm: f64,
}

#[repr(C)]
pub struct Drill {
    center: PlotPoint,
    diameter_mm: f64,
}

const LAYERS: [(&str, &str); 9] = [
    ("Copper,L1,Top", "Positive"),
    ("Copper,L2,Bot", "Positive"),
    ("Profile,NP", "Positive"),
    ("Soldermask,Top", "Negative"),
    ("Soldermask,Bot", "Negative"),
    ("Paste,Top", "Positive"),
    ("Paste,Bot", "Positive"),
    ("Legend,Top", "Positive"),
    ("Legend,Bot", "Positive"),
];

fn coordinate(value: f64) -> Option<i64> {
    let scaled = (value * UNITS_PER_MM).round();
    (scaled.is_finite() && scaled.abs() < 10_000_000_000.0).then_some(scaled as i64)
}

fn diameter(value: f64) -> Option<i64> {
    coordinate(value).filter(|&value| value > 0)
}

fn point(value: PlotPoint) -> Option<(i64, i64)> {
    Some((coordinate(value.x)?, coordinate(value.y)?))
}

fn metric(value: i64) -> String {
    let sign = if value < 0 { "-" } else { "" };
    let magnitude = value.abs();
    format!(
        "{sign}{}.{:06}",
        magnitude / 1_000_000,
        magnitude % 1_000_000
    )
}

fn gerber(layer: usize, shapes: &[PlotShape], points: &[PlotPoint]) -> Option<String> {
    let dynamic;
    let (function, polarity) = match layer {
        9..=22 => {
            dynamic = format!("Copper,L{},Inr", layer - 7);
            (dynamic.as_str(), "Positive")
        }
        35..=48 => {
            dynamic = format!("Copper,L{},Bot", layer - 32);
            (dynamic.as_str(), "Positive")
        }
        _ => *LAYERS.get(layer)?,
    };
    let mut widths = BTreeSet::from([100_000]);
    for shape in shapes {
        if shape.width_mm != 0.0 {
            widths.insert(diameter(shape.width_mm)?);
        }
    }
    let tools: BTreeMap<_, _> = widths.into_iter().zip(10..).collect();
    let mut out = format!(
        "%TF.GenerationSoftware,NODALAB,NODALAB*%\n%TF.FileFunction,{function}*%\n\
         %TF.FilePolarity,{polarity}*%\n%FSLAX46Y46*%\n%MOMM*%\n%LPD*%\nG01*\n"
    );
    for (&width, &code) in &tools {
        writeln!(out, "%ADD{code}C,{}*%", metric(width)).unwrap();
    }
    writeln!(out, "D{}*", tools[&100_000]).unwrap();
    for shape in shapes {
        let end = shape.offset.checked_add(shape.count)?;
        let vertices = points.get(shape.offset..end)?;
        let filled = shape.width_mm == 0.0;
        let mut vertices = vertices
            .iter()
            .copied()
            .map(point)
            .collect::<Option<Vec<_>>>()?;
        vertices.dedup();
        if vertices.len() < if filled { 3 } else { 2 } {
            return None;
        }
        let (first_x, first_y) = vertices[0];
        if filled {
            out.push_str("G36*\n");
            if vertices.first() != vertices.last() {
                vertices.push(vertices[0]);
            }
        } else {
            writeln!(out, "D{}*", tools[&diameter(shape.width_mm)?]).unwrap();
        }
        writeln!(out, "X{first_x}Y{first_y}D02*").unwrap();
        for &(x, y) in &vertices[1..] {
            writeln!(out, "X{x}Y{y}D01*").unwrap();
        }
        if filled {
            out.push_str("G37*\n");
        }
    }
    out.push_str("M02*\n");
    Some(out)
}

fn excellon(drills: &[Drill], plating: u8) -> Option<String> {
    let mut tools = BTreeMap::<_, BTreeSet<_>>::new();
    for drill in drills {
        tools
            .entry(diameter(drill.diameter_mm)?)
            .or_default()
            .insert(point(drill.center)?);
    }
    if tools.len() > 99 {
        return None;
    }
    let mut out = String::from("M48\n");
    match plating {
        0 => {}
        1 => out.push_str(";TYPE=PLATED\n"),
        2 => out.push_str(";TYPE=NON_PLATED\n"),
        _ => return None,
    }
    out.push_str("METRIC\nFMAT,2\n");
    for (index, &width) in tools.keys().enumerate() {
        writeln!(out, "T{:02}C{}", index + 1, metric(width)).unwrap();
    }
    out.push_str("G90\n%\nM71\n");
    for (index, positions) in tools.values().enumerate() {
        writeln!(out, "T{:02}", index + 1).unwrap();
        for &(x, y) in positions {
            writeln!(out, "X{}Y{}", metric(x), metric(y)).unwrap();
        }
    }
    out.push_str("M30\n");
    Some(out)
}

// As with the simulation interfaces, the caller owns all input and output memory.
unsafe fn read_slice<'a, T>(data: *const T, count: usize) -> Option<&'a [T]> {
    if count == 0 {
        Some(&[])
    } else if data.is_null() || count > isize::MAX as usize / size_of::<T>() {
        None
    } else {
        Some(unsafe { slice::from_raw_parts(data, count) })
    }
}

unsafe fn write_output(value: Option<String>, output: *mut u8, capacity: usize) -> isize {
    let Some(value) = value else { return -1 };
    let size = value.len();
    if !output.is_null() && capacity >= size {
        unsafe { ptr::copy_nonoverlapping(value.as_ptr(), output, size) };
    }
    size as isize
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn nodalab_pcb_gerber_v1(
    layer: usize,
    shapes: *const PlotShape,
    shape_count: usize,
    points: *const PlotPoint,
    point_count: usize,
    output: *mut u8,
    capacity: usize,
) -> isize {
    let (Some(shapes), Some(points)) = (unsafe { read_slice(shapes, shape_count) }, unsafe {
        read_slice(points, point_count)
    }) else {
        return -1;
    };
    unsafe { write_output(gerber(layer, shapes, points), output, capacity) }
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn nodalab_pcb_excellon_v1(
    drills: *const Drill,
    count: usize,
    plating: u8,
    output: *mut u8,
    capacity: usize,
) -> isize {
    let Some(drills) = (unsafe { read_slice(drills, count) }) else {
        return -1;
    };
    unsafe { write_output(excellon(drills, plating), output, capacity) }
}

#[repr(C)]
#[derive(Clone, Copy)]
pub struct NetRules {
    clearance_mm: f64,
    min_track_width_mm: f64,
    min_drill_mm: f64,
}

#[unsafe(no_mangle)]
pub extern "C" fn nodalab_pcb_net_rules_v1(base: NetRules, net: NetRules) -> NetRules {
    NetRules {
        clearance_mm: base.clearance_mm.max(net.clearance_mm),
        min_track_width_mm: base.min_track_width_mm.max(net.min_track_width_mm),
        min_drill_mm: base.min_drill_mm.max(net.min_drill_mm),
    }
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn nodalab_pcb_zone_fill_v1(
    data: *const u8,
    count: usize,
    output: *mut u8,
    capacity: usize,
) -> isize {
    let Some(data) = (unsafe { read_slice(data, count) }) else {
        return -1;
    };
    unsafe { write_output(crate::pcb_zones::fill_json(data), output, capacity) }
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn nodalab_pcb_odb_v1(
    data: *const u8,
    count: usize,
    output: *mut u8,
    capacity: usize,
) -> isize {
    let Some(data) = (unsafe { read_slice(data, count) }) else {
        return -1;
    };
    unsafe { write_output(crate::pcb_odb::odb_json(data), output, capacity) }
}

#[derive(serde::Deserialize)]
struct MechanicalDrawing {
    size: [f64; 2],
    drills: BTreeMap<String, Vec<[f64; 3]>>,
}

fn mechanical_dxf(data: &[u8]) -> Option<String> {
    let board: MechanicalDrawing = serde_json::from_slice(data).ok()?;
    let [w, h] = [diameter(board.size[0])?, diameter(board.size[1])?];
    let mut out = String::from(
        "0\nSECTION\n2\nHEADER\n9\n$ACADVER\n1\nAC1015\n9\n$INSUNITS\n70\n4\n0\nENDSEC\n",
    );
    writeln!(
        out,
        "0\nSECTION\n2\nTABLES\n0\nTABLE\n2\nLAYER\n70\n{}",
        board.drills.len() + 1
    )
    .unwrap();
    for layer in std::iter::once("BOARD_OUTLINE").chain(board.drills.keys().map(String::as_str)) {
        if !layer
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b == b'_')
        {
            return None;
        }
        writeln!(out, "0\nLAYER\n100\nAcDbSymbolTableRecord\n100\nAcDbLayerTableRecord\n2\n{layer}\n70\n0\n62\n7\n6\nCONTINUOUS").unwrap();
    }
    out.push_str("0\nENDTAB\n0\nENDSEC\n0\nSECTION\n2\nENTITIES\n");
    out.push_str(
        "0\nLWPOLYLINE\n100\nAcDbEntity\n8\nBOARD_OUTLINE\n100\nAcDbPolyline\n90\n4\n70\n1\n",
    );
    for (x, y) in [(0, 0), (w, 0), (w, h), (0, h)] {
        writeln!(out, "10\n{}\n20\n{}", metric(x), metric(y)).unwrap();
    }
    for (layer, holes) in board.drills {
        for [x, y, drill] in holes {
            let (x, y, r) = (coordinate(x)?, coordinate(y)?, diameter(drill / 2.0)?);
            if x - r < 0 || y - r < 0 || x + r > w || y + r > h {
                return None;
            }
            writeln!(
                out,
                "0\nCIRCLE\n100\nAcDbEntity\n8\n{layer}\n100\nAcDbCircle\n10\n{}\n20\n{}\n30\n0\n40\n{}",
                metric(x), metric(y), metric(r)
            ).unwrap();
        }
    }
    out.push_str("0\nENDSEC\n0\nEOF\n");
    Some(out)
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn nodalab_pcb_dxf_v1(
    data: *const u8,
    count: usize,
    output: *mut u8,
    capacity: usize,
) -> isize {
    let Some(data) = (unsafe { read_slice(data, count) }) else {
        return -1;
    };
    unsafe { write_output(mechanical_dxf(data), output, capacity) }
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn nodalab_pcb_ipc356_v1(
    data: *const u8,
    count: usize,
    output: *mut u8,
    capacity: usize,
) -> isize {
    let Some(data) = (unsafe { read_slice(data, count) }) else {
        return -1;
    };
    unsafe { write_output(crate::pcb_ipc356::export(data), output, capacity) }
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn nodalab_pcb_stack_v1(
    data: *const u8,
    count: usize,
    output: *mut u8,
    capacity: usize,
) -> isize {
    let Some(data) = (unsafe { read_slice(data, count) }) else {
        return -1;
    };
    unsafe { write_output(crate::pcb_stack::validate_json(data), output, capacity) }
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn nodalab_pcb_step_v1(
    data: *const u8,
    count: usize,
    output: *mut u8,
    capacity: usize,
) -> isize {
    let Some(data) = (unsafe { read_slice(data, count) }) else {
        return -1;
    };
    unsafe { write_output(crate::pcb_step::export(data), output, capacity) }
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn nodalab_pcb_pair_v1(
    data: *const u8,
    count: usize,
    output: *mut u8,
    capacity: usize,
) -> isize {
    let Some(data) = (unsafe { read_slice(data, count) }) else {
        return -1;
    };
    unsafe { write_output(crate::pcb_pair::route(data), output, capacity) }
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn nodalab_pcb_lengths_v1(
    data: *const u8,
    count: usize,
    output: *mut u8,
    capacity: usize,
) -> isize {
    let Some(data) = (unsafe { read_slice(data, count) }) else {
        return -1;
    };
    unsafe { write_output(crate::pcb_pair::lengths(data), output, capacity) }
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn nodalab_pcb_via_span_v1(
    data: *const u8,
    count: usize,
    output: *mut u8,
    capacity: usize,
) -> isize {
    let Some(data) = (unsafe { read_slice(data, count) }) else {
        return -1;
    };
    unsafe { write_output(crate::pcb_stack::via_span(data), output, capacity) }
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn nodalab_pcb_tune_v1(
    data: *const u8,
    count: usize,
    output: *mut u8,
    capacity: usize,
) -> isize {
    let Some(data) = (unsafe { read_slice(data, count) }) else {
        return -1;
    };
    unsafe { write_output(crate::pcb_high_speed::tune(data), output, capacity) }
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn nodalab_pcb_impedance_v1(
    data: *const u8,
    count: usize,
    output: *mut u8,
    capacity: usize,
) -> isize {
    let Some(data) = (unsafe { read_slice(data, count) }) else {
        return -1;
    };
    unsafe { write_output(crate::pcb_high_speed::impedance(data), output, capacity) }
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn nodalab_pcb_microvia_v1(
    data: *const u8,
    count: usize,
    output: *mut u8,
    capacity: usize,
) -> isize {
    let Some(data) = (unsafe { read_slice(data, count) }) else {
        return -1;
    };
    unsafe { write_output(crate::pcb_stack::microvia(data), output, capacity) }
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn nodalab_pcb_bga_v1(
    data: *const u8,
    count: usize,
    output: *mut u8,
    capacity: usize,
) -> isize {
    let Some(data) = (unsafe { read_slice(data, count) }) else {
        return -1;
    };
    unsafe { write_output(crate::pcb_routing::bga(data), output, capacity) }
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn nodalab_pcb_shove_v1(
    data: *const u8,
    count: usize,
    output: *mut u8,
    capacity: usize,
) -> isize {
    let Some(data) = (unsafe { read_slice(data, count) }) else {
        return -1;
    };
    unsafe { write_output(crate::pcb_routing::shove(data), output, capacity) }
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn nodalab_pcb_move_end_v1(
    data: *const u8,
    count: usize,
    output: *mut u8,
    capacity: usize,
) -> isize {
    let Some(data) = (unsafe { read_slice(data, count) }) else {
        return -1;
    };
    unsafe { write_output(crate::pcb_routing::move_end(data), output, capacity) }
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn nodalab_pcb_laser_stack_v1(
    data: *const u8,
    count: usize,
    output: *mut u8,
    capacity: usize,
) -> isize {
    let Some(data) = (unsafe { read_slice(data, count) }) else {
        return -1;
    };
    unsafe { write_output(crate::pcb_stack::stacked_laser(data), output, capacity) }
}

#[unsafe(no_mangle)]
pub unsafe extern "C" fn nodalab_pcb_stack_interface_v1(
    data: *const u8,
    count: usize,
    output: *mut u8,
    capacity: usize,
) -> isize {
    let Some(data) = (unsafe { read_slice(data, count) }) else {
        return -1;
    };
    unsafe { write_output(crate::pcb_stack::stacked_interface(data), output, capacity) }
}
