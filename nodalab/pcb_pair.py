"""Parallel copper geometry for a pair routed on one copper layer."""

import math

from PyQt6.QtCore import QPointF

from nodalab.pcb import PcbTrack, expanded_path, stroke_path


def _dot(a, b):
    return QPointF.dotProduct(a, b)


def _points(points):
    result = []
    for point in points:
        if not result or math.hypot((point - result[-1]).x(),
                                   (point - result[-1]).y()) > 1e-8:
            result.append(point)
    return result


def differential_tracks(board, layer, width, gap, start, finish, waypoints=()):
    """Return two tracks only after both nets and all copper clearances validate."""
    if (not all(math.isfinite(v) for v in (width, gap))
            or width < board.rules.min_track_width_mm or gap < board.rules.clearance_mm
            or layer not in ('F.Cu', 'B.Cu')):
        raise ValueError('Use a copper layer, a valid width and a gap at least as large as the board clearance.')
    start_nets = tuple(net for net, _ in start)
    if (len(set(start_nets)) != 2 or any(net in ('', '?') for net in start_nets)
            or tuple(net for net, _ in finish) != start_nets):
        raise ValueError('Select two different nets and match them at the destination.')

    line = _points([(start[0][1] + start[1][1]) / 2, *waypoints,
                    (finish[0][1] + finish[1][1]) / 2])
    if len(line) < 2:
        raise ValueError('The pair needs two distinct endpoints.')
    normals = []
    for a, b in zip(line, line[1:]):
        d = b - a
        normals.append(QPointF(-d.y(), d.x()) / math.hypot(d.x(), d.y()))
    side = 1 if _dot(start[0][1] - start[1][1], normals[0]) > 0 else -1
    if _dot(finish[0][1] - finish[1][1], normals[-1]) * side <= 0:
        raise ValueError('The pair crosses at the destination. Approach the pads from the other side.')
    offsets = [normals[0]]
    for before, after in zip(normals, normals[1:]):
        denominator = 1 + _dot(before, after)
        if denominator < 0.3:
            raise ValueError('Use a wider bend for the differential pair.')
        offsets.append((before + after) / denominator)
    offsets.append(normals[-1])

    tracks = []
    paths = []
    for index, net in enumerate(start_nets):
        distance = side * (width + gap) / 2 * (1 if index == 0 else -1)
        points = _points([start[index][1],
                          *(point + normal * distance for point, normal in zip(line, offsets)),
                          finish[index][1]])
        track = PcbTrack(net, layer, width, [(p.x(), p.y()) for p in points])
        error = board.routing_error(track)
        if error:
            raise ValueError(error)
        tracks.append(track)
        paths.append(stroke_path(track.points, width))
    if expanded_path(paths[0], max(0, gap - 0.0001)).intersects(paths[1]):
        raise ValueError('The two traces violate the requested gap. Adjust their approach or waypoints.')
    return tracks
