use crate::pcb_stack::{StackLayer, validate};
use serde::{Deserialize, Serialize};

type Point = [f64; 2];

#[derive(Deserialize)]
struct Tune {
    start: Point,
    end: Point,
    extra: f64,
    amplitude: f64,
    spacing: f64,
}

pub fn tune(bytes: &[u8]) -> Option<String> {
    let Tune {
        start,
        end,
        extra,
        amplitude,
        spacing,
    } = serde_json::from_slice(bytes).ok()?;
    if extra <= 0.0 || amplitude <= 0.0 || spacing <= 0.0 {
        return None;
    }
    let dx = end[0] - start[0];
    let dy = end[1] - start[1];
    let length = dx.hypot(dy);
    if length == 0.0 || !length.is_finite() {
        return None;
    }
    let (ux, uy) = (dx / length, dy / length);
    let mut candidates = Vec::new();
    for count in 1..=24 {
        // An excursion replaces horizontal run 2a with two diagonals of length a√2.
        let a = extra / (2.0 * (std::f64::consts::SQRT_2 - 1.0) * f64::from(count));
        let pitch = 2.0 * a + 2.0 * spacing;
        let used = pitch * f64::from(count);
        let slack = length - used - spacing;
        if a > amplitude || a < spacing || slack < 0.0 {
            continue;
        }
        for offset in [slack / 2.0, 0.0, slack] {
            for sign in [1.0, -1.0] {
                let mut path = vec![start];
                for i in 0..count {
                    let x = offset + spacing + f64::from(i) * pitch;
                    for (p, q) in [
                        (x, 0.0),
                        (x + a, sign * a),
                        (x + a + spacing, sign * a),
                        (x + 2.0 * a + spacing, 0.0),
                    ] {
                        path.push([start[0] + p * ux - q * uy, start[1] + p * uy + q * ux]);
                    }
                }
                if path.last() != Some(&end) {
                    path.push(end);
                }
                candidates.push(path);
            }
        }
    }
    serde_json::to_string(&candidates).ok()
}

#[derive(Deserialize)]
struct Line {
    stack: Vec<StackLayer>,
    trace: usize,
    planes: Vec<usize>,
    width: f64,
    spacing: Option<f64>,
}

#[derive(Serialize)]
struct Impedance {
    single_ohms: f64,
    differential_ohms: Option<f64>,
    height_mm: f64,
    relative_permittivity: f64,
    spacing_outside_range: bool,
    impedance_outside_range: bool,
}

fn estimate(line: Line) -> Result<Impedance, &'static str> {
    let Line {
        stack,
        trace,
        mut planes,
        width,
        spacing,
    } = line;
    validate(&stack).ok_or("The physical stackup is invalid.")?;
    let count = stack.len().div_ceil(2);
    if trace >= count
        || width <= 0.0
        || spacing.is_some_and(|s| s <= 0.0)
        || planes.iter().any(|&plane| plane >= count || plane == trace)
    {
        return Err("Choose a valid trace geometry and reference planes.");
    }
    planes.sort_unstable();
    let t = stack[2 * trace].thickness;
    let strip = planes.len() == 2;
    let (lower, upper) = match planes.as_slice() {
        [plane] if trace == 0 || trace + 1 == count => (trace.min(*plane), trace.max(*plane)),
        [a, b] if *a < trace && trace < *b => (*a, *b),
        _ => {
            return Err(
                "Select one reference plane for an outer trace or two surrounding planes for a stripline.",
            );
        }
    };
    let dielectric = &stack[2 * lower + 1..2 * upper];
    let er = dielectric
        .iter()
        .step_by(2)
        .next()
        .and_then(|layer| layer.relative_permittivity)
        .ok_or("Set the dielectric relative permittivity in the physical stackup.")?;
    if dielectric
        .iter()
        .step_by(2)
        .any(|layer| layer.relative_permittivity != Some(er))
    {
        return Err(
            "This approximation needs one dielectric permittivity between the selected reference planes.",
        );
    }
    let h: f64 = dielectric.iter().map(|layer| layer.thickness).sum();
    if strip {
        let above: f64 = stack[2 * lower + 1..2 * trace]
            .iter()
            .map(|layer| layer.thickness)
            .sum();
        let below: f64 = stack[2 * trace + 1..2 * upper]
            .iter()
            .map(|layer| layer.thickness)
            .sum();
        if (above - below).abs() > 0.02 * (above + below) {
            return Err(
                "The selected stripline is asymmetric. Choose planes equidistant from the trace.",
            );
        }
        if h - t <= 2.0 * width || h <= 4.0 * t {
            return Err("Stripline dimensions are outside the AN-905 geometry range.");
        }
    } else if width > 2.0 * h {
        return Err("Microstrip width exceeds twice the dielectric height.");
    }
    // TI/National Semiconductor AN-905, appendix A: edge-coupled, quasi-static.
    let cross_section = 0.67 * (0.8 * width + t);
    let single = if strip {
        (60.0 / er.sqrt()) * (4.0 * h / (std::f64::consts::PI * cross_section)).ln()
    } else {
        (60.0 / (0.475 * er + 0.67).sqrt()) * (4.0 * h / cross_section).ln()
    };
    if !single.is_finite() || single <= 0.0 {
        return Err("Geometry is outside the model range.");
    }
    let ratio = spacing.map(|gap| gap / h);
    let differential = ratio.map(|ratio| {
        let (coefficient, decay) = if strip { (0.374, 2.9) } else { (0.48, 0.96) };
        2.0 * single * (1.0 - coefficient * (-decay * ratio).exp())
    });
    Ok(Impedance {
        single_ohms: single,
        differential_ohms: differential,
        height_mm: h,
        relative_permittivity: er,
        spacing_outside_range: ratio
            .is_some_and(|r| !(0.2..=if strip { 1.5 } else { 3.0 }).contains(&r)),
        impedance_outside_range: !(20.0..=150.0).contains(&single)
            || differential.is_some_and(|value| !(20.0..=150.0).contains(&value)),
    })
}

pub fn impedance(bytes: &[u8]) -> Option<String> {
    let line: Line = serde_json::from_slice(bytes).ok()?;
    serde_json::to_string(&estimate(line)).ok()
}
