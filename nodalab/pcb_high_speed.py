"""Connect the board's physical stackup and copper to the native SI tools."""
from dataclasses import replace
import json
import math

from nodalab.engine.native_pcb import structured_pcb
from nodalab.pcb import expanded_path, stroke_path, subtract_path
from nodalab.pcb_pair import track_lengths


def impedance(board, layer, planes, width, spacing=None):
    copper = board.copper_layers
    request = dict(stack=[vars(item) for item in board.stackup], trace=copper.index(layer),
                   planes=[copper.index(plane) for plane in planes], width=width, spacing=spacing)
    result = json.loads(structured_pcb('nodalab_pcb_impedance_v1', json.dumps(request, allow_nan=False).encode()))
    if 'Err' in result:
        raise ValueError(result['Err'])
    return result['Ok']


def tuned_points(board, track, target, amplitude, segment=None):
    if not all(math.isfinite(value) for value in (target, amplitude)) or amplitude <= 0:
        raise ValueError('Set a finite target length and positive maximum excursion.')
    length, = track_lengths([track])
    if target <= length + 1e-6:
        raise ValueError('Choose a target longer than the current trace.')

    clearance = board.rules.clearance_between(track.net, track.net)
    spacing = (track.width_mm + clearance) * math.sqrt(2)
    copper = [entry for entry in board.copper_items(include_zones=False) if entry[0] is not track]
    same_net = [shape for obj, shape, layers in copper
                if obj.net == track.net and track.layer in layers]
    segments = list(zip(track.points, track.points[1:]))
    indices = sorted(range(len(segments)), key=lambda i: math.dist(*segments[i]), reverse=True)
    if segment is not None:
        indices = [segment]

    for index in indices:
        start, end = segments[index]
        old = stroke_path((start, end), track.width_mm)
        existing = expanded_path(old, clearance)
        kept = [stroke_path(line, track.width_mm) for i, line in enumerate(segments) if i != index]
        request = dict(start=start, end=end, extra=target - length, amplitude=amplitude, spacing=spacing)
        candidates = json.loads(structured_pcb(
            'nodalab_pcb_tune_v1', json.dumps(request, allow_nan=False).encode()))
        for path in candidates:
            local = stroke_path(path, track.width_mm)
            removed = subtract_path(old, local)
            added = subtract_path(expanded_path(local, clearance), existing)
            if any(removed.intersects(shape) for shape in same_net):
                continue
            if any(added.intersects(shape) for shape in (*same_net, *kept)):
                continue
            points = [*track.points[:index], *(tuple(point) for point in path), *track.points[index + 2:]]
            candidate = replace(track, points=points)
            if board.routing_error(candidate, copper) is None:
                return points
    raise ValueError('No legal meander fits the trace at the requested length and excursion.')
