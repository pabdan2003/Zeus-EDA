"""Input and overlays for silicon mask editing. Layout coordinates are integer DBUs, Y up."""
from math import ceil
from PyQt6.QtCore import Qt, QPointF, QRectF
from PyQt6.QtGui import QColor, QPen, QPolygonF, QPainterPath
from PyQt6.QtWidgets import QGraphicsView, QLabel
from .style import COLORS


def scene_point(point):
    return QPointF(point[0], -point[1])


class MaskCanvas(QGraphicsView):
    def __init__(self, parent):
        super().__init__(parent)
        self.editor = parent
        self.units = .001
        self.coords = QLabel()
        self.mode = 'select'
        self.pending = []
        self.selected = None
        self.cursor_xy = (0, 0)
        self.drag_origin = None
        self.preview = QPainterPath()
        self.target = None

    @property
    def pitch(self):
        return max(1, round(self.editor.grid.value()/self.units))

    def snap(self, pos):
        point = self.mapToScene(pos)
        step = self.pitch
        return (round(point.x()/step)*step, round(-point.y()/step)*step)

    def set_mode(self, mode):
        self.cancel()
        self.mode = mode
        self.viewport().setCursor(Qt.CursorShape.ArrowCursor if mode == 'select'
                                  else Qt.CursorShape.CrossCursor)
        self.editor.hint.setText({
            'select': self.tr('Drag to move · Drag empty space to pan · Del to remove'),
            'rect': self.tr('Drag between opposite corners · Esc to cancel'),
            'polygon': self.tr('Click vertices · Enter or right-click to close · Esc to cancel'),
            'path': self.tr('Click route points · Enter or right-click to finish · Esc to cancel'),
            'pin': self.tr('Click metal to label a port · Esc to cancel'),
            'route': self.tr('Metal1–5 · Click two terminals on the same layer · Esc to cancel'),
            'instance': self.tr('Click to place an instance · Esc to cancel'),
        }[mode])
        self.setFocus()

    def cancel(self):
        self.pending.clear()
        self.selected = None
        self.drag_origin = None
        self.preview = QPainterPath()
        self.viewport().update()

    def drawBackground(self, painter, rect):
        super().drawBackground(painter, rect)
        if not hasattr(self.editor, 'grid'):
            return
        pitch = self.pitch
        scale = self.transform().m11()
        if scale <= 0:
            return
        while pitch*scale < 13:
            pitch *= 5
        painter.save()
        painter.setPen(QPen(QColor(COLORS['panel_brd']), 0))
        xs = range(ceil(rect.left()/pitch)*pitch, ceil(rect.right()), pitch)
        ys = range(ceil(rect.top()/pitch)*pitch, ceil(rect.bottom()), pitch)
        painter.drawPoints(QPolygonF([QPointF(x, y) for y in ys for x in xs]))
        painter.setPen(QPen(QColor(COLORS['grid_line']), 0))
        painter.drawLine(QPointF(rect.left(), 0), QPointF(rect.right(), 0))
        painter.drawLine(QPointF(0, rect.top()), QPointF(0, rect.bottom()))
        painter.restore()

    def drawForeground(self, painter, rect):
        painter.save()
        pen = QPen(QColor(COLORS['text']))
        pen.setCosmetic(True)
        pen.setStyle(Qt.PenStyle.DashLine)
        painter.setPen(pen)
        if self.pending:
            if self.editor.live.isChecked() and self.mode in ('rect','path','route'):
                limit = self.editor.width_warning(self.mode,self.pending[0],self.cursor_xy)
                if limit:
                    pen.setColor(QColor('#ff425e'))
                    painter.setPen(pen)
                    painter.save()
                    anchor = self.mapFromScene(scene_point(self.cursor_xy))
                    painter.resetTransform()
                    painter.drawText(anchor.x()+10,anchor.y()-10,f'DRC · min {limit} nm')
                    painter.restore()
            pts = self.pending + [self.cursor_xy]
            if self.mode == 'rect':
                painter.drawRect(QRectF(scene_point(pts[0]), scene_point(pts[1])).normalized())
            else:
                if self.mode == 'polygon':
                    pts.append(pts[0])
                if self.mode == 'path':
                    pen.setCosmetic(False)
                    pen.setWidthF(self.editor.track_width())
                    pen.setStyle(Qt.PenStyle.SolidLine)
                    pen.setCapStyle(Qt.PenCapStyle.FlatCap)
                    painter.setPen(pen)
                painter.drawPolyline(QPolygonF([scene_point(pt) for pt in pts]))
        if not self.preview.isEmpty():
            if self.drag_origin:
                painter.translate(scene_point(self.cursor_xy) - scene_point(self.drag_origin))
            painter.scale(1, -1)
            painter.drawPath(self.preview)
        painter.restore()

    def mousePressEvent(self, event):
        self.setFocus()
        self.cursor_xy = self.snap(event.pos())
        if event.button() == Qt.MouseButton.RightButton:
            self.finish()
            return
        if event.button() != Qt.MouseButton.LeftButton:
            return super().mousePressEvent(event)
        if self.mode == 'select':
            self.cancel()
            pos = self.mapToScene(event.pos())
            self.selected, self.preview = self.editor.hit(QPointF(pos.x(), -pos.y()))
            if self.selected is None:
                return super().mousePressEvent(event)
            shape = self.editor.library[self.editor.current]['shapes'][self.selected]
            if 'layer' in shape:
                self.editor.layer.setValue(shape['layer'][0])
                self.editor.datatype.setValue(shape['layer'][1])
                if 'width' in shape:
                    self.editor.width_box.setValue(shape['width']*self.units)
            self.drag_origin = self.cursor_xy
        elif self.mode == 'pin':
            self.editor.place_pin(self.cursor_xy)
        elif self.mode == 'route' and self.pending:
            start = self.pending.pop()
            self.editor.autoroute(start, self.cursor_xy)
        elif self.mode == 'instance':
            x, y = self.cursor_xy
            self.editor.add(dict(ref=self.target, xy=[[x,y]], cols=1, rows=1,
                                 mirror=False, angle=0, scale=1))
        elif not self.pending or self.pending[-1] != self.cursor_xy:
            self.pending.append(self.cursor_xy)
        self.viewport().update()

    def mouseMoveEvent(self, event):
        self.cursor_xy = self.snap(event.pos())
        x, y = self.cursor_xy
        self.coords.setText(f'X  {x*self.units:.3f}    Y  {y*self.units:.3f} µm')
        if self.pending or self.drag_origin:
            self.viewport().update()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            x, y = self.snap(event.pos())
            if self.mode == 'rect' and self.pending:
                a, b = self.pending[0]
                self.pending = [(a,b), (x,b), (x,y), (a,y)] if a != x and b != y else []
                self.finish()
                return
            if self.drag_origin:
                a, b = self.drag_origin
                self.drag_origin = None
                if (x,y) != (a,b):
                    self.editor.modify('move', x-a, y-b)
                return
        super().mouseReleaseEvent(event)

    def finish(self):
        points = list(self.pending)
        self.pending.clear()
        self.viewport().update()
        if not points:
            return
        shape = dict(layer=self.editor.current_layer(), xy=points)
        if self.mode == 'path':
            if len(points) < 2:
                return
            shape.update(width=self.editor.track_width(), cap=0)
        else:
            if points[0] != points[-1]:
                points.append(points[0])
            if len(points) < 4 or not sum(a*d-b*c for (a,b),(c,d) in zip(points,points[1:])):
                return
        self.editor.add(shape)

    def keyPressEvent(self, event):
        key = event.key()
        if key == Qt.Key.Key_Escape:
            self.editor.select_btn.click()
        elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.finish()
        elif key in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            if self.pending:
                self.pending.pop()
                self.viewport().update()
            else:
                self.editor.modify('delete')
        elif key == Qt.Key.Key_R:
            self.editor.modify('rotate')
        else:
            super().keyPressEvent(event)
