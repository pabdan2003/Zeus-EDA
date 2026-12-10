use std::slice;

fn edge(a: [f32; 3], b: [f32; 3], x: f32, y: f32) -> f32 {
    (b[0] - a[0]) * (y - a[1]) - (b[1] - a[1]) * (x - a[0])
}

/// Rasterize an orthographic mesh over a board whose visible faces are labeled
/// in an RGBA image. Plane 0 is the background. Other planes store depth as
/// a function of the pixel center.
///
/// The caller owns the arrays for the duration of the call. All lengths must
/// match the supplied vertex, face, plane and image dimensions.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn nodalab_pcb_raster_v1(
    width: usize,
    height: usize,
    points: *const [f32; 3],
    point_count: usize,
    faces: *const [u32; 3],
    colors: *const [u8; 4],
    face_count: usize,
    board: *const [u8; 4],
    planes: *const [f32; 3],
    plane_count: usize,
    output: *mut [u8; 4],
) {
    if width == 0 || height == 0 || point_count == 0 || face_count == 0 {
        return;
    }
    let Some(pixel_count) = width.checked_mul(height) else {
        return;
    };
    let points = unsafe { slice::from_raw_parts(points, point_count) };
    let faces = unsafe { slice::from_raw_parts(faces, face_count) };
    let colors = unsafe { slice::from_raw_parts(colors, face_count) };
    let board = unsafe { slice::from_raw_parts(board, pixel_count) };
    let planes = unsafe { slice::from_raw_parts(planes, plane_count) };
    let output = unsafe { slice::from_raw_parts_mut(output, pixel_count) };
    let mut depth = vec![f32::NEG_INFINITY; pixel_count];

    for (&[ia, ib, ic], &color) in faces.iter().zip(colors) {
        let (Some(&a), Some(&b), Some(&c)) = (
            points.get(ia as usize),
            points.get(ib as usize),
            points.get(ic as usize),
        ) else {
            continue;
        };
        let area = edge(a, b, c[0], c[1]);
        if !area.is_finite() || area.abs() < 1e-5 {
            continue;
        }
        let left = a[0].min(b[0]).min(c[0]).floor() as usize;
        let right = (a[0].max(b[0]).max(c[0]).ceil() as usize).min(width);
        let top = a[1].min(b[1]).min(c[1]).floor() as usize;
        let bottom = (a[1].max(b[1]).max(c[1]).ceil() as usize).min(height);
        if left >= right || top >= bottom {
            continue;
        }
        let inv = area.recip();
        let step_a = (b[1] - c[1]) * inv;
        let step_b = (c[1] - a[1]) * inv;
        let step_c = (a[1] - b[1]) * inv;
        let start_x = left as f32 + 0.5;
        for y in top..bottom {
            let sy = y as f32 + 0.5;
            let mut wa = edge(b, c, start_x, sy) * inv;
            let mut wb = edge(c, a, start_x, sy) * inv;
            let mut wc = edge(a, b, start_x, sy) * inv;
            for x in left..right {
                if wa >= -1e-5 && wb >= -1e-5 && wc >= -1e-5 {
                    let i = y * width + x;
                    let z = wa * a[2] + wb * b[2] + wc * c[2];
                    if z >= depth[i] {
                        let label = board[i][0] as usize;
                        let visible = label == 0
                            || planes.get(label).is_some_and(|plane| {
                                z >= plane[0] * (x as f32 + 0.5) + plane[1] * sy + plane[2] - 1e-4
                            });
                        if visible {
                            depth[i] = z;
                            output[i] = color;
                        }
                    }
                }
                wa += step_a;
                wb += step_b;
                wc += step_c;
            }
        }
    }
}
