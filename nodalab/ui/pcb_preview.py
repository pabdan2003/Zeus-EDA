"""Interactive view of the PCB geometry in millimetres."""

import math

import numpy as np

from PyQt6.QtCore import QEvent, QPointF, QRectF, Qt
from PyQt6.QtGui import (
    QColor, QFont, QInputDevice, QPainter, QPainterPath, QPolygonF, QTransform,
)
from PyQt6.QtWidgets import (
    QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget,
)

from nodalab.pcb import pad_shape, stroke_path, subtract_path, via_shape
from nodalab.ui.style import COLORS


class PcbPreview(QWidget):
    THICKNESS_MM = 1.6

    def __init__(self, board, parent=None):
        super().__init__(parent)
        self.board = board
        self.setAccessibleName(self.tr("Interactive board preview"))
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMinimumSize(360, 270)
        self._last_point = None
        self._models = self._place_models()
        self._pads = [
            (footprint, pad, footprint.transform().map(pad_shape(pad)))
            for footprint in board.footprints for pad in footprint.pads
        ]
        self._tracks = [(track.layer, stroke_path(track.points, track.width_mm))
                        for track in board.tracks]
        self._vias = [(via.layers, via_shape(via)) for via in board.vias]
        holes = QPainterPath()
        holes.setFillRule(Qt.FillRule.WindingFill)
        for diameter, point in [
            *((pad.drill_mm, fp.pad_position(pad)) for fp, pad, _ in self._pads),
            *((via.drill_mm, (via.x_mm, via.y_mm)) for via in board.vias),
        ]:
            if diameter > 0:
                holes.addEllipse(QPointF(*point), diameter / 2, diameter / 2)
        self._bounds = QRectF(*board.outline) if board.outline else QRectF()
        surface = QPainterPath()
        surface.addRect(self._bounds)
        self._surface = subtract_path(surface, holes)
        self.reset_view()

    def _place_models(self):
        result = {'F.Cu': [], 'B.Cu': []}
        for fp in self.board.footprints:
            model = fp.model_3d
            if model is None:
                continue
            xyz = model.positioned_vertices()
            placement = fp.transform()
            xyz[:, :2] = xyz[:, :2] @ [
                [placement.m11(), placement.m12()],
                [placement.m21(), placement.m22()],
            ] + [fp.x_mm, fp.y_mm]
            side = 1 if fp.side == 'F.Cu' else -1
            xyz[:, 2] = (xyz[:, 2] + self.THICKNESS_MM / 2) * side
            result[fp.side].append((xyz, np.asarray(model.faces), np.asarray(model.colors)))
        return result

    def _paint_models(self, painter, layer, center, origin, scale, cy, sy, cp, sp):
        faces = []
        for xyz, indices, colors in self._models[layer]:
            x, y, z = xyz.T
            x, y = x - center.x(), y - center.y()
            horizontal = cy * x - sy * y
            forward = sy * x + cy * y
            vertical = forward * cp - z * sp
            depth = forward * sp + z * cp
            projected = np.column_stack((horizontal * scale + origin.x(),
                                         vertical * scale + origin.y()))
            points = projected[indices]
            face_depths = depth[indices].mean(axis=1)
            geometry = xyz[indices]
            normals = np.cross(geometry[:, 1] - geometry[:, 0], geometry[:, 2] - geometry[:, 0])
            magnitude = np.maximum(np.linalg.norm(normals, axis=1), 1e-10)
            light = np.abs(normals @ np.array([-0.29, -0.49, 0.82])) / magnitude
            for d, triangle, rgb in zip(face_depths, points, colors * (0.66 + light[:, None] * 0.34)):
                faces.append((d, triangle, rgb.astype(int)))
        painter.setPen(Qt.PenStyle.NoPen)
        for _, points, rgb in sorted(faces, key=lambda face: face[0]):
            painter.setBrush(QColor(*map(int, rgb)))
            painter.drawPolygon(QPolygonF(QPointF(*point) for point in points))

    def reset_view(self):
        self.yaw = -25
        self.pitch = 39
        self.zoom = 1.0
        self._zoom_offset = QPointF()
        self.update()

    def view_side(self, back=False):
        self.yaw = 0
        self.pitch = 163 if back else 17
        self.zoom = 1.0
        self._zoom_offset = QPointF()
        self.update()

    def _orbit(self, yaw, pitch):
        self.yaw = (self.yaw + yaw) % 360
        self.pitch = min(179, max(1, self.pitch + pitch))
        self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._last_point = event.position()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            self.setFocus()
            event.accept()
        else:
            super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._last_point is not None:
            delta = event.position() - self._last_point
            self._last_point = event.position()
            self._orbit(delta.x() * 0.55, delta.y() * 0.55)
            event.accept()
        else:
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._last_point = None
            self.unsetCursor()
            event.accept()
        else:
            super().mouseReleaseEvent(event)

    def _zoom_by(self, multiplier, anchor=None):
        next_zoom = min(8.0, max(0.35, self.zoom * multiplier))
        center = QRectF(self.rect()).center()
        relative_anchor = (anchor if anchor is not None else center) - center
        # Scale both the image and its offset around the cursor's viewport position.
        self._zoom_offset = relative_anchor + (
            self._zoom_offset - relative_anchor) * (next_zoom / self.zoom)
        self.zoom = next_zoom
        self.update()

    def event(self, event):
        if event.type() == QEvent.Type.NativeGesture:
            gesture = event.gestureType()
            if gesture == Qt.NativeGestureType.ZoomNativeGesture:
                self._zoom_by(1 + event.value(), event.position())
            elif gesture == Qt.NativeGestureType.RotateNativeGesture:
                self._orbit(event.value(), 0)
            elif gesture == Qt.NativeGestureType.PanNativeGesture:
                movement = event.delta()
                self._orbit(movement.x() * 0.55, movement.y() * 0.55)
            else:
                return super().event(event)
            event.accept()
            return True
        return super().event(event)

    def wheelEvent(self, event):
        if event.phase() == Qt.ScrollPhase.ScrollMomentum:
            event.accept()
            return
        pixels = event.pixelDelta()
        if event.deviceType() == QInputDevice.DeviceType.TouchPad or not pixels.isNull():
            # Qt delivers two-finger movement on macOS as pixel scroll events.
            if not pixels.isNull():
                self._orbit(pixels.x() * 0.55, pixels.y() * 0.55)
            elif not event.angleDelta().isNull():
                angle = event.angleDelta()
                self._orbit(angle.x() / 8, angle.y() / 8)
        else:
            self._zoom_by(1.15 ** (event.angleDelta().y() / 120), event.position())
        event.accept()

    def keyPressEvent(self, event):
        rotations = {
            Qt.Key.Key_Left: (-7, 0), Qt.Key.Key_Right: (7, 0),
            Qt.Key.Key_Up: (0, -7), Qt.Key.Key_Down: (0, 7),
        }
        if event.key() in rotations:
            self._orbit(*rotations[event.key()])
        elif event.key() in (Qt.Key.Key_Plus, Qt.Key.Key_Equal):
            self._zoom_by(1.15)
        elif event.key() == Qt.Key.Key_Minus:
            self._zoom_by(1 / 1.15)
        elif event.key() == Qt.Key.Key_0:
            self.reset_view()
        else:
            super().keyPressEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.fillRect(self.rect(), QColor(COLORS['bg']))
        if self._bounds.isEmpty():
            painter.setPen(QColor(COLORS['text']))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter,
                             self.tr("Define the board outline to preview it in 3D."))
            return

        self._paint_board(painter, self._bounds)

    def _paint_board(self, painter, bounds):
        yaw, pitch = math.radians(self.yaw), math.radians(self.pitch)
        cy, sy = math.cos(yaw), math.sin(yaw)
        cp, sp = math.cos(pitch), math.sin(pitch)
        half = self.THICKNESS_MM / 2
        side = 1 if cp >= 0 else -1
        center = bounds.center()
        diameter = math.hypot(bounds.width(), bounds.height())
        scale = min(self.width(), self.height()) * 0.90 * self.zoom / diameter
        origin = QRectF(self.rect()).center() + self._zoom_offset

        def plane(z):
            return QTransform(scale * cy, scale * sy * cp,
                              -scale * sy, scale * cy * cp,
                              origin.x() - scale * (cy * center.x() - sy * center.y()),
                              origin.y() - scale * ((sy * center.x() + cy * center.y()) * cp + z * sp))

        def depth(x, y, z):
            return (sy * (x - center.x()) + cy * (y - center.y())) * sp + z * cp

        def walls(corners, bottom, top, materials):
            lower, upper = plane(bottom), plane(top)
            edges = []
            for index, start in enumerate(corners):
                end = corners[(index + 1) % len(corners)]
                middle = (start + end) / 2
                polygon = QPolygonF((lower.map(start), lower.map(end),
                                     upper.map(end), upper.map(start)))
                edges.append((depth(middle.x(), middle.y(), (top + bottom) / 2),
                              polygon, materials[index % len(materials)]))
            painter.setPen(Qt.PenStyle.NoPen)
            for _, polygon, color in sorted(edges, key=lambda edge: edge[0]):
                painter.setBrush(QColor(color))
                painter.drawPolygon(polygon)

        corners = (bounds.topLeft(), bounds.topRight(), bounds.bottomRight(), bounds.bottomLeft())
        walls(corners, -half, half, ('#365347', '#6f6443', '#897651', '#525944'))
        front = plane(side * half)
        face = front.map(self._surface)
        layer = 'F.Cu' if side == 1 else 'B.Cu'
        painter.fillPath(face, QColor('#255445'))
        painter.save()
        painter.setClipPath(face)
        for track_layer, track in self._tracks:
            if track_layer == layer:
                painter.fillPath(front.map(track), QColor('#417965'))
        for footprint, pad, shape in self._pads:
            if layer in footprint.pad_layers(pad):
                painter.fillPath(front.map(shape), QColor('#ccac6a'))
        for layers, via in self._vias:
            if layer in layers:
                painter.fillPath(front.map(via), QColor('#ccac6a'))

        footprints = [fp for fp in self.board.footprints if fp.side == layer]
        for footprint in footprints:
            placement = footprint.transform()
            for stroke in footprint.silkscreen:
                painter.fillPath(front.map(placement.map(stroke.path())), QColor('#d4e0d5'))
        silk_layer = layer.replace('.Cu', '.SilkS')
        for text in self.board.texts:
            if text.layer != silk_layer:
                continue
            font = QFont('Menlo')
            font.setPixelSize(100)
            label = QPainterPath()
            label.addText(QPointF(), font, text.text)
            height = label.boundingRect().height()
            if height:
                factor = text.size_mm / height
                placement = QTransform().translate(text.x_mm, text.y_mm).rotate(text.angle)
                if side == -1:
                    placement.scale(-1, 1)
                placement.scale(factor, factor)
                painter.fillPath(front.map(placement.map(label)), QColor('#d4e0d5'))
        painter.restore()

        for footprint in sorted(footprints, key=lambda fp: depth(fp.x_mm, fp.y_mm, half * side)):
            if footprint.model_3d is not None:
                continue
            width, height = footprint.width_mm, footprint.height_mm
            name = footprint.footprint_name
            color = '#303b40'
            round_body = name.startswith(('C_Radial', 'LED_THT'))
            if name.startswith('LED_THT'):
                width = height = min(width, height, 5.0)
                color = '#a63c39'
            elif name.startswith('C_Radial'):
                color = '#4f646a'
            if ('Axial' in name or name.startswith(('DIP-', 'SOIC-'))) and footprint.silkscreen:
                body_silk = footprint.silkscreen[0].path().boundingRect()
                width, height = body_silk.width(), body_silk.height()
            if name.startswith('R_Axial'):
                color = '#b39773'
            thickness = min(4.0, max(0.35, min(width, height) * 0.68))
            placement = footprint.transform()
            if round_body:
                local = [QPointF(width * math.cos(angle) / 2, height * math.sin(angle) / 2)
                         for angle in (i * math.tau / 20 for i in range(20))]
            else:
                body = QRectF(-width / 2, -height / 2, width, height)
                local = (body.topLeft(), body.topRight(), body.bottomRight(), body.bottomLeft())
            outline = tuple(placement.map(point) for point in local)
            bottom, top = half * side, (half + thickness) * side
            dark = QColor(color).darker(145).name()
            medium = QColor(color).darker(120).name()
            walls(outline, bottom, top, (dark, medium, dark, medium) if not round_body else (medium,))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(color))
            painter.drawPolygon(QPolygonF(plane(top).map(point) for point in outline))

        self._paint_models(painter, layer, center, origin, scale, cy, sy, cp, sp)


class PcbPreviewDialog(QDialog):
    def __init__(self, board, parent=None):
        super().__init__(parent)
        self.setWindowTitle(self.tr("PCB 3D View"))
        self.resize(910, 660)
        layout = QVBoxLayout(self)
        controls = QHBoxLayout()
        layout.addLayout(controls)
        self.preview = PcbPreview(board, self)
        for title, action in (
            (self.tr("Front"), self.preview.view_side),
            (self.tr("Back"), lambda: self.preview.view_side(True)),
            (self.tr("Reset view"), self.preview.reset_view),
        ):
            button = QPushButton(title)
            button.clicked.connect(lambda checked=False, callback=action: callback())
            controls.addWidget(button)
        controls.addStretch()
        if board.outline:
            controls.addWidget(QLabel(self.tr("{width:g} × {height:g} mm").format(
                width=board.outline[2], height=board.outline[3])))
        layout.addWidget(self.preview, 1)
        layout.addWidget(QLabel(self.tr(
            "Trackpad: two fingers to orbit, pinch to zoom · Mouse: drag to orbit, wheel to zoom"
        )))
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.button(QDialogButtonBox.StandardButton.Close).setText(self.tr('Close'))
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.preview.setFocus()
