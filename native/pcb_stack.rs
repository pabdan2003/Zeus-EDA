use serde::Deserialize;

#[derive(Deserialize)]
pub struct StackLayer {
    pub name: String,
    pub material: String,
    pub thickness: f64,
    pub relative_permittivity: Option<f64>,
}

pub fn validate(stack: &[StackLayer]) -> Option<f64> {
    if !(3..=31).contains(&stack.len()) || stack.len() % 2 == 0 {
        return None;
    }
    let mut thickness = 0.0;
    for (index, layer) in stack.iter().enumerate() {
        let expected = match index {
            0 => "F.Cu".to_owned(),
            last if last == stack.len() - 1 => "B.Cu".to_owned(),
            internal if internal % 2 == 0 => format!("In{}.Cu", index / 2),
            _ => format!("Dielectric{}", index / 2 + 1),
        };
        if layer.name != expected
            || layer.material.trim().is_empty()
            || layer.material.chars().any(char::is_control)
            || !(0.001..=100.0).contains(&layer.thickness)
            || layer
                .relative_permittivity
                .is_some_and(|er| index % 2 == 0 || !(1.0..=100.0).contains(&er))
        {
            return None;
        }
        thickness += layer.thickness;
    }
    (thickness <= 100.0).then_some(thickness)
}

pub fn validate_json(bytes: &[u8]) -> Option<String> {
    let stack: Vec<StackLayer> = serde_json::from_slice(bytes).ok()?;
    serde_json::to_string(&validate(&stack)?).ok()
}

pub fn via_span(bytes: &[u8]) -> Option<String> {
    let (count, a, b): (usize, usize, usize) = serde_json::from_slice(bytes).ok()?;
    if !(2..=16).contains(&count) || a >= count || b >= count || a == b {
        return None;
    }
    let (first, last) = (a.min(b), a.max(b));
    let kind = match (first == 0, last + 1 == count) {
        (true, true) => "through",
        (false, false) => "buried",
        _ => "blind",
    };
    serde_json::to_string(&(first, last, kind)).ok()
}

pub fn microvia(bytes: &[u8]) -> Option<String> {
    let (layers, drill, pad, depth): (usize, f64, f64, f64) = serde_json::from_slice(bytes).ok()?;
    let error = if layers != 2 {
        Some("A laser microvia must connect adjacent copper layers.")
    } else if !(0.075..=0.150).contains(&drill) || pad + 1e-9 < drill + 0.10 || pad > 1.0 {
        Some("Use a 0.075–0.150 mm microvia drill with at least a 0.050 mm annular ring.")
    } else if depth <= 0.0 || depth > drill + 1e-9 {
        Some("Microvia depth exceeds its drill diameter. Use a thinner build-up dielectric.")
    } else {
        None
    };
    serde_json::to_string(&error).ok()
}

pub fn stacked_laser(bytes: &[u8]) -> Option<String> {
    let (copper, start, destination): (usize, usize, usize) = serde_json::from_slice(bytes).ok()?;
    if !(3..=16).contains(&copper)
        || start >= copper
        || destination == 0
        || destination >= copper - 1
        || (start != 0 && start != copper - 1)
    {
        return None;
    }
    let steps = if start < destination {
        (start..destination)
            .map(|layer| [layer, layer + 1])
            .collect::<Vec<_>>()
    } else {
        (destination + 1..=start)
            .rev()
            .map(|layer| [layer, layer - 1])
            .collect::<Vec<_>>()
    };
    serde_json::to_string(&steps).ok()
}

pub fn stacked_interface(bytes: &[u8]) -> Option<String> {
    let (a, b): ([usize; 2], [usize; 2]) = serde_json::from_slice(bytes).ok()?;
    let direction = a[0].cmp(&a[1]);
    let compatible = a[0].abs_diff(a[1]) == 1
        && b[0].abs_diff(b[1]) == 1
        && direction == b[0].cmp(&b[1])
        && (a[1] == b[0] || b[1] == a[0]);
    serde_json::to_string(&compatible).ok()
}
