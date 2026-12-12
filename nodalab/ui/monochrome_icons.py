"""Small line icons that do not depend on the system's emoji fonts."""

from PyQt6.QtCore import QPointF, QRect, QRectF, Qt
from PyQt6.QtGui import QColor, QIcon, QIconEngine, QPainter, QPen, QPixmap, QPolygonF

from nodalab.ui.style import COLORS


# Strokes are defined on a 16 x 16 grid, in the same style as the schematic.
_STROKES = {
    'close': (((4,4),(12,12)), ((12,4),(4,12))),
    'new': (((3,2),(10,2),(13,5),(13,14),(3,14),(3,2)), ((5,8),(11,8)), ((8,5),(8,11))),
    'undo': (((6,3),(2,7),(6,11)), ((2,7),(11,7),(14,10),(14,13))),
    'redo': (((10,3),(14,7),(10,11)), ((14,7),(5,7),(2,10),(2,13))),
    'rect': (((2,3),(14,3),(14,13),(2,13),(2,3)),),
    'polygon': (((2,6),(8,2),(14,6),(12,14),(4,14),(2,6)),),
    'pin': (((2,8),(8,8)), ((8,5),(14,5),(14,11),(8,11),(8,5))),
    'pair': (((2,11),(5,11),(11,4),(14,4)), ((2,14),(6,14),(12,7),(14,7))),
    'auto': (((2,12),(6,12),(10,6),(14,6)), ((5,2),(5,7)), ((2.5,4.5),(7.5,4.5))),
    'duplicate': (((6,6),(14,6),(14,14),(6,14),(6,6)), ((3,10),(2,10),(2,2),(10,2),(10,3))),
    'delete': (((2,4),(14,4)), ((4,4),(5,14),(11,14),(12,4)), ((6,2),(10,2))),
    'plus': (((3,8),(13,8)), ((8,3),(8,13))),
    'minus': (((3,8),(13,8)),),
    'block': (((4,4),(12,4),(12,12),(4,12),(4,4)), ((1,6),(4,6)), ((1,10),(4,10)), ((12,8),(15,8))),

    'select': (((12, 12), (4, 4), (4, 10)), ((4, 4), (10, 4))),
    'route': (((2, 12), (6, 12), (11, 5), (14, 5)), ((2, 10), (2, 14)),
              ((14, 3), (14, 7))),
    'fit': (((2, 6), (2, 2), (6, 2)), ((10, 2), (14, 2), (14, 6)),
            ((14, 10), (14, 14), (10, 14)), ((6, 14), (2, 14), (2, 10))),
    'cube': (((8, 2), (14, 5), (14, 11), (8, 14), (2, 11), (2, 5), (8, 2)),
             ((2, 5), (8, 8), (14, 5)), ((8, 8), (8, 14))),
    'wire': (
        ((3, 13), (4, 9), (10, 3), (13, 6), (7, 12), (3, 13)),
        ((9, 4), (12, 7)),
    ),
    'power': (((4, 3), (4, 13), (13, 13), (4, 3)), ((4, 10), (7, 10), (7, 13))),
    'folder': (((2, 13), (2, 4), (7, 4), (9, 6), (14, 6), (14, 13), (2, 13)),),
    'reload': (((12, 2), (12, 6), (8, 6)),),
    'save': (
        ((3, 2), (11, 2), (14, 5), (14, 14), (3, 14), (3, 2)),
        ((6, 2), (6, 6), (10, 6), (10, 2)),
        ((6, 14), (6, 10), (11, 10), (11, 14)),
    ),
    'keypad': (
        ((2, 4), (14, 4), (14, 12), (2, 12), (2, 4)),
        ((5, 7), (6, 7)), ((8, 7), (9, 7)), ((11, 7), (12, 7)), ((5, 10), (11, 10)),
    ),
    'settings': (
        ((8, 2), (8, 4)), ((8, 12), (8, 14)), ((2, 8), (4, 8)), ((12, 8), (14, 8)),
        ((4, 4), (5, 5)), ((11, 11), (12, 12)), ((12, 4), (11, 5)), ((5, 11), (4, 12)),
    ),
}


def _polygon(points):
    return QPolygonF(QPointF(x, y) for x, y in points)


class _LineIcon(QIconEngine):
    def __init__(self, name):
        super().__init__()
        self.name = name

    def clone(self):
        return _LineIcon(self.name)

    def paint(self, painter, rect, mode, state):
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        size = min(rect.width(), rect.height())
        painter.translate(rect.x() + (rect.width() - size) / 2,
                          rect.y() + (rect.height() - size) / 2)
        painter.scale(size / 16, size / 16)
        color = QColor(COLORS['text'])
        if mode == QIcon.Mode.Disabled:
            color.setAlpha(100)
        painter.setPen(QPen(color, 1.35, Qt.PenStyle.SolidLine,
                            Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        for stroke in _STROKES.get(self.name, ()):
            painter.drawPolyline(_polygon(stroke))
        if self.name == 'settings':
            painter.drawEllipse(QRectF(4, 4, 8, 8))
            painter.drawEllipse(QRectF(7, 7, 2, 2))
        elif self.name == 'via':
            painter.drawEllipse(QRectF(2, 2, 12, 12))
            painter.drawEllipse(QRectF(6, 6, 4, 4))
        elif self.name == 'reload':
            painter.drawArc(QRectF(3, 3, 10, 10), 75 * 16, 285 * 16)
        elif self.name in ('play', 'stop'):
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(color)
            if self.name == 'play':
                painter.drawPolygon(_polygon(((4, 2), (13, 8), (4, 14))))
            else:
                painter.drawRect(QRectF(3, 3, 10, 10))
        painter.restore()

    def pixmap(self, size, mode, state):
        pixmap = QPixmap(size)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        self.paint(painter, QRect(0, 0, size.width(), size.height()), mode, state)
        painter.end()
        return pixmap


def line_icon(name):
    return QIcon(_LineIcon(name))
