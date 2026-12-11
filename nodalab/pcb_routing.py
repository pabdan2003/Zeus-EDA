"""Validate native routing proposals against the PCB editor's physical copper."""
import csv
from dataclasses import replace
import json
import math

from PyQt6.QtCore import QPointF


from nodalab.engine.native_pcb import structured_pcb
from nodalab.pcb import (PcbFootprint, PcbPad, PcbTrack, PcbVia,
                         expanded_path, stroke_path, via_shape)

BGA_FOOTPRINT = 'BGA'


def _native(operation, **request):
    return json.loads(structured_pcb(
        f'nodalab_pcb_{operation}_v1', json.dumps(request, allow_nan=False).encode()))


def import_bga(mapping, reference, diameter, origin):
    if not reference or not math.isfinite(diameter) or diameter <= 0:
        raise ValueError('Use a reference and a positive pad diameter.')
    rows = csv.DictReader(mapping)
    if not {'ball', 'x_mm', 'y_mm', 'net'}.issubset(rows.fieldnames or ()):
        raise ValueError('BGA CSV needs ball, x_mm, y_mm and net columns.')
    pads = []
    ball_names = set()
    positions = set()
    for row in rows:
        try:
            ball = row['ball'].strip().upper()
            net = row['net'].strip() or '?'
            x, y = float(row['x_mm']), float(row['y_mm'])
        except (TypeError, ValueError, AttributeError) as error:
            raise ValueError('Invalid BGA ball or coordinates.') from error
        if (not ball.isascii() or not ball.isalnum() or len(ball) > 4 or ball in ball_names
                or not all(math.isfinite(v) for v in (x, y)) or (x, y) in positions):
            raise ValueError('Use unique ball names of up to four ASCII letters or digits and finite unique positions.')
        if len(pads) == 512:
            raise ValueError('The BGA import limit is 512 balls.')
        ball_names.add(ball)
        positions.add((x, y))
        pads.append(PcbPad(len(pads) + 1, x, y, net, diameter, diameter,
                           'circle', 0, 'smd', ('F.Cu',), label=ball))
    if len({pad.x_mm for pad in pads}) < 2 or len({pad.y_mm for pad in pads}) < 2:
        raise ValueError('A BGA needs at least two rows and two columns.')
    xmin, xmax = min(p.x_mm for p in pads), max(p.x_mm for p in pads)
    ymin, ymax = min(p.y_mm for p in pads), max(p.y_mm for p in pads)
    for pad in pads:
        pad.x_mm -= (xmin + xmax) / 2
        pad.y_mm -= (ymin + ymax) / 2
    return PcbFootprint(reference, BGA_FOOTPRINT, '', BGA_FOOTPRINT, origin.x(), origin.y(), 0,
                        xmax - xmin + diameter + .6, ymax - ymin + diameter + .6, pads)


def _entry(obj):
    if isinstance(obj, PcbTrack):
        return obj, stroke_path(obj.points, obj.width_mm), (obj.layer,)
    return obj, via_shape(obj), obj.layers


def bga_escape(board, footprint, destination, technology, width, *, in_pad=False):
    if board.outline is None or destination == footprint.side:
        raise ValueError('Define the PCB area and select a different escape layer.')
    pads = [p for p in footprint.pads if p.pad_type == 'smd' and footprint.side in board.pad_layers(footprint, p)]
    if len(pads) < 4:
        raise ValueError('Select a BGA footprint with a grid of SMD balls.')
    xs, ys = sorted({pad.x_mm for pad in pads}), sorted({pad.y_mm for pad in pads})
    if len(xs) < 2 or len(ys) < 2:
        raise ValueError('The selected footprint is not a ball grid.')
    px = min(b - a for a, b in zip(xs, xs[1:]))
    py = min(b - a for a, b in zip(ys, ys[1:]))
    if min(px, py) < .1:
        raise ValueError('Ball positions do not form supported grid channels.')
    half_x, half_y = footprint.width_mm / 2, footprint.height_mm / 2
    bounds = [min(xs[0] - px / 2, -half_x), min(ys[0] - py / 2, -half_y),
              max(xs[-1] + px / 2, half_x), max(ys[-1] + py / 2, half_y)]
    transform = footprint.transform()
    source = footprint.side
    endpoints = source, destination
    trial = (board.new_laser_stack(0, 0, '?', *endpoints) if in_pad else
             [board.new_via(0, 0, '?', endpoints, technology)])
    for stage in trial:
        if error := board.via_size_error(stage):
            raise ValueError(error)
    copper = board.copper_items(include_zones=False)
    drills = board.drill_holes()
    pad_shapes = [shape for obj, shape, _ in copper if any(obj is p for p in pads)]
    track_copper = [(obj, shape) for obj, shape, layers in copper
                    if (destination if in_pad else source) in layers and isinstance(obj, PcbTrack)]
    tracks, vias, failures = [], [], []
    for pad in sorted(pads, key=lambda p: (min(p.x_mm-bounds[0], bounds[2]-p.x_mm,
                                               p.y_mm-bounds[1], bounds[3]-p.y_mm), p.number)):
        if pad.net in ('', '?'):
            continue
        position = QPointF(*footprint.pad_position(pad))
        pad_stack = board.new_laser_stack(
            position.x(), position.y(), pad.net, *endpoints, in_pad=True,
            land=min(.27, min(pad.width_mm, pad.height_mm) - .002),
        ) if in_pad else []
        if (all(stage in board.vias for stage in pad_stack)
                and any(obj.net == pad.net and shape.contains(position) for obj, shape in track_copper)):
            continue
        trace_width = max(width, board.rules.width_for(pad.net))
        candidates = _native('bga', pad=[pad.x_mm, pad.y_mm], bounds=bounds,
                             pitch=[px, py], margin=max(px, py) / 2 + trace_width, in_pad=in_pad)
        used = set()
        rejected_vias = set()
        for candidate in candidates:
            local = [tuple(p) for p in candidate['entry']]
            center = local[-1]
            if center in rejected_vias:
                continue
            points = [(pt.x(), pt.y()) for pt in
                      (transform.map(QPointF(*p)) for p in (candidate['entry'] + candidate['exit']))]
            split = len(local)
            x, y = points[split - 1]
            stages = pad_stack if in_pad else [board.new_via(x, y, pad.net, endpoints, technology)]
            if center not in used:
                if not in_pad:
                    full_land = expanded_path(via_shape(stages[0], drilled=False), board.rules.clearance_mm)
                    if any(full_land.intersects(shape) for shape in pad_shapes):
                        rejected_vias.add(center)
                        continue
                stack_drills = list(drills)
                for stage in stages:
                    if stage in board.vias:
                        continue
                    if board.routing_error(stage, copper, drills=stack_drills):
                        rejected_vias.add(center)
                        break
                    stack_drills.append((stage, x, y, stage.drill_mm))
                if center in rejected_vias:
                    continue
                used.add(center)
            escape = PcbTrack(pad.net, destination, trace_width, points[split:])
            local_tracks = [escape] if in_pad else [PcbTrack(pad.net, source, trace_width, points[:split]), escape]
            if any(board.routing_error(track, copper) for track in local_tracks):
                continue
            stages = [stage for stage in stages if stage not in board.vias]
            tracks.extend(local_tracks)
            vias.extend(stages)
            copper.extend(_entry(obj) for obj in (*local_tracks, *stages))
            drills.extend((stage, x, y, stage.drill_mm) for stage in stages)
            break
        else:
            failures.append(pad.label or str(pad.number))
    return tracks, vias, failures


def _conflict(board, first, second):
    a, pa, la = first
    b, pb, lb = second
    return ((a.net in ('', '?') or a.net != b.net) and bool(set(la).intersection(lb))
            and expanded_path(pa, board.rules.clearance_between(a.net, b.net)).intersects(pb))


def shove_tracks(board, route):
    """Plan a bounded local shove. Changes are returned for an atomic editor commit."""
    originals = [*board.tracks, *board.vias]
    slot = {id(obj): i for i, obj in enumerate(originals)}
    copper = board.copper_items(include_zones=False)
    fixed = [entry for entry in copper if id(entry[0]) not in slot]
    entries = [_entry(obj) for obj in originals]
    route_entry = _entry(route)
    if board.routing_error(route, fixed):
        return {}

    def contacts(obj, entry, others):
        return {i for i, (other, shape, layers) in enumerate(others)
                if other is not obj and other.net == obj.net and set(entry[2]).intersection(layers)
                and entry[1].intersects(shape)}

    def continuity(state):
        net_items = {originals[i].net for i in state}
        after = [state.get(i, entry) for i, entry in enumerate(entries)]
        before_all, after_all = entries + fixed, after + fixed
        for i, entry in state.items():
            if contacts(originals[i], entries[i], before_all) != contacts(entry[0], entry, after_all):
                return False
        if board.zones:
            clone = replace(board, tracks=[entry[0] for entry in after[:len(board.tracks)]],
                            vias=[entry[0] for entry in after[len(board.tracks):]])
            for net in net_items:
                def groups(board):
                    return {frozenset((fp.reference, pad.number) for fp, pad in group)
                            for group in board._routing_groups(net)}
                if groups(board) != groups(clone):
                    return False
        return True

    def candidates(index, pushing):
        obj = originals[index]
        if isinstance(obj, PcbVia) and obj.copper_filled:
            return
        guide = pushing.points if isinstance(pushing, PcbTrack) else [
            (pushing.x_mm - .1, pushing.y_mm), (pushing.x_mm + .1, pushing.y_mm)]
        path = obj.points if isinstance(obj, PcbTrack) else [(obj.x_mm, obj.y_mm)]
        step = max(.10, board.rules.clearance_mm / 2)
        for proposal in _native('shove', path=path, route=guide, step=step, budget=3.0):
            if isinstance(obj, PcbTrack):
                yield {index: _entry(replace(obj, points=[tuple(p) for p in proposal['path']]))}
                continue
            x, y = proposal['path'][0]
            shifted = replace(obj, x_mm=x, y_mm=y)
            changes = {index: _entry(shifted)}
            connected = contacts(obj, entries[index], entries + fixed)
            for j in sorted(connected):
                if j >= len(board.tracks):
                    break
                adjacent = originals[j]
                old = (obj.x_mm, obj.y_mm)
                start = (x, y) if math.dist(adjacent.points[0], old) < 1e-7 else None
                end = (x, y) if math.dist(adjacent.points[-1], old) < 1e-7 else None
                if start is None and end is None:
                    break
                alternatives = _native('move_end', path=adjacent.points, start=start, end=end)
                for path in alternatives:
                    trace = _entry(replace(adjacent, points=[tuple(p) for p in path]))
                    if board.routing_error(trace[0], fixed) is None and not _conflict(board, trace, route_entry):
                        changes[j] = trace
                        break
                else:
                    break
            else:
                yield changes

    remaining = 520

    def resolve(state):
        nonlocal remaining
        protected = [route_entry, *state.values()]
        for i, proposal in enumerate(protected):
            if any(_conflict(board, proposal, prior) for prior in protected[:i]):
                return None
        order = (*range(len(board.tracks), len(entries)), *range(len(board.tracks)))
        for i in order:
            existing = entries[i]
            if i in state:
                continue
            pushing = next((entry[0] for entry in protected if _conflict(board, entry, existing)), None)
            if pushing is None:
                continue
            if len(state) >= 5:
                return None
            for change in candidates(i, pushing):
                remaining -= 1
                if remaining <= 0:
                    return None
                if set(change).intersection(state):
                    continue
                if any(board.routing_error(entry[0], fixed, drills=[]) for entry in change.values()):
                    continue
                result = resolve(state | change)
                if result is not None:
                    return result
            return None
        after = [state.get(i, entry) for i, entry in enumerate(entries)]
        vias = [entry[0] for entry in after[len(board.tracks):]]
        drills = [row for row in board.drill_holes() if not isinstance(row[0], PcbVia)]
        drills.extend((via, via.x_mm, via.y_mm, via.drill_mm) for via in vias)
        if any(board.routing_error(item, fixed, drills=drills)
               for item, _, _ in state.values() if isinstance(item, PcbVia)):
            return None
        return state if continuity(state) else None

    result = resolve({})
    if not result:
        return {}
    return {i: entry[0] for i, entry in result.items()}
