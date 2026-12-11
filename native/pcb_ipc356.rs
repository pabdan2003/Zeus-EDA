use serde::Deserialize;
use std::collections::{BTreeMap, BTreeSet};
use std::fmt::Write;

#[derive(Deserialize)]
struct TestPoint {
    net: String,
    reference: String,
    pin: String,
    position: [f64; 2],
    size: [f64; 2],
    drill: f64,
    angle: f64,
    access: u8,
    mask: u8,
    npth: bool,
    via: bool,
    span: Option<[u8; 2]>,
}

fn micrometres(value: f64, max: f64) -> Option<i64> {
    let units = (value * 1000.0).round();
    (units.is_finite() && units.abs() <= max).then_some(units as i64)
}

fn ascii_name(name: &str) -> bool {
    name.bytes().all(|c| c.is_ascii_graphic())
}

pub fn export(input: &[u8]) -> Option<String> {
    let points: Vec<TestPoint> = serde_json::from_slice(input).ok()?;
    let nets: BTreeSet<_> = points.iter().map(|p| p.net.as_str()).collect();
    let mut aliases = BTreeMap::new();
    let mut out =
        String::from("P  JOB   NODALAB\nP  UNITS CUST 1\nP  VER   IPC-D-356A\nP  IMAGE PRIMARY\n");
    let mut sequence = 0;
    for &net in &nets {
        if net == "N/C" || (net.len() <= 14 && ascii_name(net)) {
            continue;
        }
        if net.len() > 58 || !net.bytes().all(|c| c.is_ascii_graphic() || c == b' ') {
            return None;
        }
        let alias = loop {
            sequence += 1;
            if sequence > 9999 {
                return None;
            }
            let candidate = format!("N{sequence:04}");
            if !nets.contains(candidate.as_str()) {
                break candidate;
            }
        };
        writeln!(out, "P NNAME {alias} {net}").unwrap();
        aliases.insert(net.to_owned(), alias);
    }
    for record in points {
        let TestPoint {
            net,
            reference,
            pin,
            position: [x, y],
            size: [width, height],
            drill,
            angle,
            access,
            mask,
            npth,
            via,
            span,
        } = record;
        if reference.len() > 6
            || !ascii_name(&reference)
            || pin.len() > 4
            || !ascii_name(&pin)
            || access > 99
            || mask > 3
            || width <= 0.0
            || height < 0.0
            || drill < 0.0
            || !angle.is_finite()
        {
            return None;
        }
        let net = aliases
            .get(net.as_str())
            .map_or(net.as_str(), String::as_str);
        let (x, y) = (micrometres(x, 999_999.0)?, micrometres(y, 999_999.0)?);
        let (w, h) = (micrometres(width, 9999.0)?, micrometres(height, 9999.0)?);
        if w == 0 || (height > 0.0 && h == 0) {
            return None;
        }
        let drill_field = if drill > 0.0 {
            let diameter = micrometres(drill, 9999.0)?;
            if diameter == 0 {
                return None;
            }
            format!("D{diameter:04}{}", if npth { 'U' } else { 'P' })
        } else {
            String::from("      ")
        };
        let code = if span.is_some() {
            307
        } else if npth {
            367
        } else if drill > 0.0 {
            317
        } else {
            327
        };
        let angle = angle.round().rem_euclid(360.0) as u16;
        let mid = if via { 'M' } else { ' ' };
        let line = format!(
            "{code}{net:<14}   {reference:<6}-{pin:<4}{mid}{drill_field}A{access:02}X{x:+07}Y{y:+07}X{w:04}Y{h:04}R{angle:03} S{mask}"
        );
        if let Some([first, last]) = span {
            if !via || npth || drill == 0.0 || first < 1 || first >= last || last > 16 {
                return None;
            }
            writeln!(out, "{line}L{first:02}L{last:02}").unwrap();
        } else {
            writeln!(out, "{line:80}").unwrap();
        }
    }
    out.push_str("999\n");
    Some(out)
}
