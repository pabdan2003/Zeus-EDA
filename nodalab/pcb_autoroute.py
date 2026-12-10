"""Geometry and layer preferences for the PCB autorouter."""

from functools import lru_cache
from heapq import heappop, heappush
import math

from PyQt6.QtCore import QRectF

from nodalab.pcb import PcbTrack, PcbVia, expanded_path, stroke_path


def _direct_paths(start, end):
    dx, dy = end[0] - start[0], end[1] - start[1]
    diagonal = min(abs(dx), abs(dy))
    x, y = math.copysign(diagonal, dx), math.copysign(diagonal, dy)
    for corner in ((start[0] + x, start[1] + y), (end[0] - x, end[1] - y)):
        yield list(dict.fromkeys((start, corner, end)))


def _length(points):
    return sum(math.dist(a, b) for a, b in zip(points, points[1:]))


def _straighten(points, clear):
    result = []
    for point in points:
        if result and math.dist(result[-1], point) < 1e-8:
            continue
        if len(result) > 1:
            a, b = result[-2:]
            x, y = b[0] - a[0], b[1] - a[1]
            u, v = point[0] - b[0], point[1] - b[1]
            if abs(x * v - y * u) < 1e-8 and x * u + y * v > 0:
                result.pop()
        result.append(point)

    i = 0
    while i < len(result) - 2:
        for j in range(len(result) - 1, i + 1, -1):
            old = result[i:j + 1]
            for candidate in _direct_paths(old[0], old[-1]):
                if (len(candidate) < len(old) or _length(candidate) < _length(old) - 1e-8
                        ) and all(clear(a, b) for a, b in zip(candidate, candidate[1:])):
                    result[i:j + 1] = candidate
                    break
            else:
                continue
            break
        i += 1
    return result


def route_path(board, width, start, end, start_layers, end_layers, net, layers, direct_only):
    if width < board.rules.min_track_width_mm:
        return None
    outline = board.outline or (0.0, 0.0, board.width_mm, board.height_mm)
    ox, oy, board_w, board_h = outline
    edge = board.rules.edge_clearance_mm + width / 2
    interior = QRectF(*outline).adjusted(edge, edge, -edge, -edge)

    def inside(p):
        return (interior.left() < p[0] < interior.right()
                and interior.top() < p[1] < interior.bottom())

    if not inside(start) or not inside(end) or start == end:
        return None
    via_drill = max(0.3, board.rules.min_drill_mm)
    via_diameter = max(0.7, board.rules.min_drill_mm + 0.4)
    drills = [
        (fp.pad_position(pad), pad.drill_mm)
        for fp in board.footprints for pad in fp.pads if pad.drill_mm > 0
    ] + [((via.x_mm, via.y_mm), via.drill_mm) for via in board.vias]
    copper = [entry for entry in board.copper_items() if entry[0].net != net]
    obstacles = {layer: [] for layer in layers}
    for _, shape, shape_layers in copper:
        clearance = expanded_path(shape, board.rules.clearance_mm)
        bounds = clearance.boundingRect()
        for layer in layers:
            if layer in shape_layers:
                obstacles[layer].append((bounds, clearance))

    @lru_cache(maxsize=65536)
    def clear(layer, a, b):
        if not inside(a) or not inside(b):
            return False
        if a == b:
            return True
        r = width / 2
        left, top = min(a[0], b[0]), min(a[1], b[1])
        bounds = QRectF(left - r, top - r, abs(b[0] - a[0]) + width, abs(b[1] - a[1]) + width)
        possible = [shape for rect, shape in obstacles[layer] if bounds.intersects(rect)]
        if not possible:
            return True
        track = stroke_path((a, b), width)
        return not any(track.intersects(shape) for shape in possible)

    def connection(layer, a, b):
        if a == b:
            return [a]
        return next((path for path in _direct_paths(a, b)
                     if all(clear(layer, p, q) for p, q in zip(path, path[1:]))), None)

    for layer in layers:
        if layer in start_layers and layer in end_layers:
            path = connection(layer, start, end)
            if path:
                return [(*point, layer) for point in path]
    if direct_only:
        return None

    step = max(0.5, math.sqrt(board_w * board_h / 90000))
    max_x, max_y = math.floor(board_w / step), math.floor(board_h / step)

    def point(cell):
        return ox + cell[0] * step, oy + cell[1] * step

    def anchors(near, available):
        x = round((near[0] - ox) / step)
        y = round((near[1] - oy) / step)
        result = {}
        for layer in layers:
            if layer not in available:
                continue
            for i in range(max(0, x - 1), min(max_x, x + 1) + 1):
                for j in range(max(0, y - 1), min(max_y, y + 1) + 1):
                    node = (i, j, layer)
                    path = connection(layer, near, point(node))
                    if path:
                        result[node] = path
        return result

    starts, goals = anchors(start, start_layers), anchors(end, end_layers)
    if not starts or not goals:
        return None

    queue, costs, predecessors = [], {}, {}
    goal, best = None, math.inf
    for node, path in starts.items():
        cost = _length(path)
        costs[node] = cost
        heappush(queue, (cost + math.dist(point(node), end), cost, node))

    @lru_cache(maxsize=65536)
    def via_clear(x, y):
        center = point((x, y))
        if any(math.dist(center, hole) < (via_drill + drill) / 2 + board.rules.clearance_mm
               for hole, drill in drills):
            return False
        return board.routing_error(PcbVia(*center, net, drill_mm=via_drill,
                                          diameter_mm=via_diameter), copper) is None

    def add(parent, node, cost):
        if cost < costs.get(node, math.inf):
            predecessors[node] = parent
            costs[node] = cost
            heappush(queue, (cost + math.dist(point(node), end), cost, node))

    while queue:
        estimate, cost, node = heappop(queue)
        if estimate >= best:
            break
        if costs.get(node) != cost:
            continue
        if node in goals:
            total = cost + _length(goals[node])
            if total < best:
                goal, best = node, total
        x, y, layer = node
        parent = predecessors.get(node)
        heading = (x - parent[0], y - parent[1]) if parent and parent[2] == layer else None
        for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1),
                       (-1, -1), (-1, 1), (1, -1), (1, 1)):
            nxt = x + dx, y + dy, layer
            if (0 <= nxt[0] <= max_x and 0 <= nxt[1] <= max_y and
                    clear(layer, point(node), point(nxt))):
                turn = 0.7 if heading is not None and heading != (dx, dy) else 0.0
                add(node, nxt, cost + math.hypot(dx, dy) * step + turn)
        if len(layers) > 1 and via_clear(x, y):
            other = layers[1] if layer == layers[0] else layers[0]
            add(node, (x, y, other), cost + 20.0)

    if goal is None:
        return None

    nodes = [goal]
    while nodes[-1] in predecessors:
        nodes.append(predecessors[nodes[-1]])
    nodes.reverse()
    points = [(*p, nodes[0][2]) for p in starts[nodes[0]]]
    points.extend((*point(node), node[2]) for node in nodes[1:])
    points.extend((*p, goal[2]) for p in reversed(goals[goal][:-1]))

    simplified = []
    first = 0
    for i in range(1, len(points) + 1):
        if i == len(points) or points[i][2] != points[first][2]:
            layer = points[first][2]
            run = _straighten([p[:2] for p in points[first:i]],
                              lambda a, b: clear(layer, a, b))
            simplified.extend((*p, layer) for p in run)
            first = i
    return simplified
