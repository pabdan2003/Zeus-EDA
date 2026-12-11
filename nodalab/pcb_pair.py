"""Parallel copper geometry for a pair routed on one copper layer."""

import json
import math

from nodalab.engine.native_pcb import structured_pcb
from nodalab.pcb import PcbTrack, expanded_path, stroke_path


def track_lengths(tracks):
    payload = json.dumps([track.points for track in tracks], allow_nan=False).encode()
    return json.loads(structured_pcb('nodalab_pcb_lengths_v1', payload))


def differential_tracks(board, layer, width, gap, start, finish, waypoints=()):
    """Return two tracks only after both nets and all copper clearances validate."""
    if (not all(math.isfinite(v) for v in (width, gap))
            or width < board.rules.min_track_width_mm or gap < board.rules.clearance_mm
            or layer not in board.copper_layers):
        raise ValueError('Use a copper layer, a valid width and a gap at least as large as the board clearance.')
    start_nets = tuple(net for net, _ in start)
    if (len(set(start_nets)) != 2 or any(net in ('', '?') for net in start_nets)
            or tuple(net for net, _ in finish) != start_nets):
        raise ValueError('Select two different nets and match them at the destination.')

    def xy(point):
        return point.x(), point.y()

    payload = json.dumps({
        'start': [xy(point) for _, point in start],
        'finish': [xy(point) for _, point in finish],
        'waypoints': [xy(point) for point in waypoints],
        'pitch': width + gap,
    }, allow_nan=False).encode()
    result = json.loads(structured_pcb('nodalab_pcb_pair_v1', payload))
    if 'Err' in result:
        raise ValueError(result['Err'])

    tracks = []
    paths = []
    for net, points in zip(start_nets, result['Ok']):
        track = PcbTrack(net, layer, width, [tuple(point) for point in points])
        error = board.routing_error(track)
        if error:
            raise ValueError(error)
        tracks.append(track)
        paths.append(stroke_path(track.points, width))
    if expanded_path(paths[0], max(0, gap - 0.0001)).intersects(paths[1]):
        raise ValueError('The two traces violate the requested gap. Adjust their approach or waypoints.')
    return tracks
