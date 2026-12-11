"""Adapt the board's Qt paths to the Rust copper-fill engine."""
from dataclasses import dataclass
import json
import math

from PyQt6.QtCore import QRectF, Qt
from PyQt6.QtGui import QPainterPath, QTransform

from nodalab.engine.native_pcb import structured_pcb


@dataclass(frozen=True)
class PcbZone:
    net: str
    layer: str
    points: tuple[tuple[float, float], ...]
    gap: float = .25
    spoke_width: float = .35
    priority: int = 0
    thermal: bool = True
    remove_islands: bool = False
    keepout: bool = False

    def __post_init__(self):
        if ((not self.keepout and self.net in ('', '?')) or not self.layer.endswith('.Cu')
                or len(set(self.points)) < 3 or any(
                    len(p) != 2 or not all(math.isfinite(value) for value in p) for p in self.points)
                or not math.isfinite(self.gap) or self.gap < 0
                or not math.isfinite(self.spoke_width) or self.spoke_width <= 0):
            raise ValueError('A copper zone needs a net, a copper layer and a finite polygon.')

    def outline(self):
        return path_from_contours((self.points,))


@dataclass(eq=False)
class PcbZoneIsland:
    zone: PcbZone
    contours: list

    @property
    def net(self):
        return self.zone.net

    @property
    def layer(self):
        return self.zone.layer

    def path(self):
        return path_from_contours(self.contours)


def path_from_contours(contours):
    result = QPainterPath()
    result.setFillRule(Qt.FillRule.OddEvenFill)
    for vertices in contours:
        result.moveTo(*vertices[0])
        for x, y in vertices[1:]:
            result.lineTo(x, y)
        result.closeSubpath()
    return result


def contours_of(path):
    return [[(point.x() / 100, point.y() / 100) for point in polygon]
            for polygon in path.toSubpathPolygons(QTransform.fromScale(100, 100))
            if len(polygon) >= 4]


def fill_board_zones(board, copper):
    if not board.zones or board.outline is None:
        return []
    from nodalab.pcb import PcbPad, PcbVia

    bits = {layer: 1 << i for i, layer in enumerate(board.copper_layers)}
    shapes = [{'net': obj.net, 'layers': sum(bits.get(layer, 0) for layer in set(layers)),
               'contours': contours_of(path), 'thermal': isinstance(obj, (PcbPad, PcbVia))}
              for obj, path, layers in copper if not path.isEmpty()]
    for obj, x, y, diameter in board.drill_holes():
        if getattr(obj, 'pad_type', None) == 'npth':
            drill = QPainterPath()
            drill.addEllipse(QRectF(x - diameter / 2, y - diameter / 2, diameter, diameter))
            shapes.append({'net': '?', 'layers': sum(bits.values()), 'contours': contours_of(drill), 'thermal': False})
    nets = {item['net'] for item in shapes} | {zone.net for zone in board.zones}
    payload = json.dumps({
        'outline': board.outline, 'edge_clearance': board.rules.edge_clearance_mm,
        'clearance': {net: board.rules.for_net(net)[0] for net in sorted(nets)},
        'zones': [dict(vars(zone), layer=bits[zone.layer]) for zone in board.zones],
        'copper': shapes,
    }, allow_nan=False).encode()
    cached = getattr(board, '_zone_result', None)
    if cached is not None and cached[0] == payload:
        return cached[1]
    islands = json.loads(structured_pcb('nodalab_pcb_zone_fill_v1', payload))
    result = [PcbZoneIsland(board.zones[item['zone']], item['contours']) for item in islands]
    board._zone_result = (payload, result)
    return result
