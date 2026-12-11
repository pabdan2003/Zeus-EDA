"""Interactive view of the PCB geometry in millimetres."""

import ctypes
from functools import lru_cache
import math

import numpy as np

from PyQt6.QtCore import QEvent, QPointF, QRectF, Qt
from PyQt6.QtGui import (
    QColor, QFont, QImage, QInputDevice, QPainter, QPainterPath, QPolygonF, QTransform,
)
from PyQt6.QtWidgets import (
    QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget,
)

from nodalab.engine.native_library import engine_symbol
from nodalab.pcb import LAYER_COLORS, pad_shape, stroke_path, subtract_path, via_shape
from nodalab.ui.style import COLORS


def pcb_layer_color(board, name):
    layers = board.layers if board is not None else ()
    color = QColor(next((layer.color for layer in layers if layer.name == name), ''))
    return color if color.isValid() else QColor(LAYER_COLORS.get(name, '#e9eee6'))


@lru_cache(maxsize=1)
def _rasterizer():
    draw = engine_symbol('nodalab_pcb_raster_v1')
    size, ptr = ctypes.c_size_t, ctypes.c_void_p
    draw.argtypes = [size, size, ptr, size, ptr, ptr, size, ptr, ptr, size, ptr]
    draw.restype = None
    return draw


class PcbPreview(QWidget):
    def __init__(self, board, parent=None, *, show_unmodelled=True):
        super().__init__(parent)
        self.board = board
        self.show_unmodelled = show_unmodelled
        self.setAccessibleName(self.tr("Interactive board preview"))
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMinimumSize(360, 270)
        self._last_point = None
        self._place_models()
        self._pads = [
            (footprint, pad, footprint.transform().map(pad_shape(pad)))
            for footprint in board.footprints for pad in footprint.pads
        ]
        self._tracks = [(track.layer, stroke_path(track.points, track.width_mm))
                        for track in board.tracks]
        self._vias = [(via.layers, via_shape(via)) for via in board.vias]
        self._bounds = QRectF(*board.outline) if board.outline else QRectF()
        surface = QPainterPath()
        surface.addRect(self._bounds)
        self._surfaces = {}
        through = QPainterPath()
        through.setFillRule(Qt.FillRule.WindingFill)
        openings = {layer: QPainterPath() for layer in ('F.Cu', 'B.Cu')}
        self._blind_floors = {layer: [] for layer in openings}
        for path in openings.values():
            path.setFillRule(Qt.FillRule.WindingFill)
        for obj, x, y, diameter in board.drill_holes():
            if getattr(obj, "copper_filled", False):
                continue
            layers = board.drill_layers(obj)
            radius = diameter / 2
            if layers == board.copper_layers:
                through.addEllipse(QPointF(x, y), radius, radius)
            else:
                for layer, path in openings.items():
                    if layer in layers:
                        hole = QPainterPath()
                        hole.addEllipse(QPointF(x, y), radius, radius)
                        path.addPath(hole)
                        bottom, top = board.drill_depth(obj)
                        self._blind_floors[layer].append((bottom if layer == 'F.Cu' else top, hole))
        self._surface = subtract_path(surface, through)
        for layer, path in openings.items():
            self._surfaces[layer] = subtract_path(self._surface, path)
        self._tracks[:0] = [(island.layer, island.path().intersected(self._surface))
                            for island in board.zone_islands()]
        self.reset_view()

    def refresh_models(self):
        self._place_models()
        self.update()

    def _place_models(self):
        vertices, faces, palette = [], [], []
        vertex_offset = 0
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
            xyz[:, 2] = (xyz[:, 2] + self.board.thickness_mm / 2) * side
            indices = np.asarray(model.faces)
            geometry = xyz[indices]
            normals = np.cross(geometry[:, 1] - geometry[:, 0], geometry[:, 2] - geometry[:, 0])
            magnitude = np.maximum(np.linalg.norm(normals, axis=1), 1e-10)
            light = np.abs(normals @ np.array([-0.29, -0.49, 0.82])) / magnitude
            colors = np.full((len(indices), 4), 255, dtype=np.uint8)
            colors[:, :3] = np.asarray(model.colors) * (0.66 + light[:, None] * 0.34)
            vertices.append(xyz)
            faces.append(np.asarray(indices + vertex_offset, dtype=np.uint32))
            palette.append(colors)
            vertex_offset += len(xyz)
        self._vertices = np.concatenate(vertices) if vertices else np.empty((0, 3))
        self._faces = np.concatenate(faces) if faces else np.empty((0, 3), dtype=np.uint32)
        self._palette = np.concatenate(palette) if palette else np.empty((0, 4), dtype=np.uint8)

    def _paint_models(self, painter, center, origin, scale, cy, sy, cp, sp, occluders):
        if not len(self._faces):
            return
        dpr = self.devicePixelRatioF()
        width, height = round(self.width() * dpr), round(self.height() * dpr)
        sx, sy_px = width / self.width(), height / self.height()
        occlusion = QImage(width, height, QImage.Format.Format_RGBA8888)
        occlusion.fill(Qt.GlobalColor.black)
        stencil = QPainter(occlusion)
        stencil.scale(sx, sy_px)

        # The stencil stores one plane index per pixel, rendered in the same
        # order as the PCB. The plane equation recovers its depth at that pixel.
        planes = [(0., 0., 0.)]
        horizontal = (cy, -sy, 0.)
        vertical = (sy * cp, cy * cp, -sp)
        depth = (sy * sp, cy * sp, cp)
        board_center = (center.x(), center.y(), 0.)
        for axis, value, path in occluders:
            if abs(depth[axis]) < 1e-8:
                continue
            dx, dy = -horizontal[axis] / scale, -vertical[axis] / scale
            intercept = value - board_center[axis] - dx * origin.x() - dy * origin.y()
            stencil.fillPath(path, QColor(len(planes), 0, 0))
            planes.append((dx / (depth[axis] * sx), dy / (depth[axis] * sy_px),
                           intercept / depth[axis]))
        stencil.end()

        x, y, z = self._vertices.T
        x, y = x - center.x(), y - center.y()
        forward = sy * x + cy * y
        points = np.column_stack(((scale * (cy * x - sy * y) + origin.x()) * sx,
                                  (scale * (forward * cp - z * sp) + origin.y()) * sy_px,
                                  forward * sp + z * cp)).astype(np.float32)
        planes = np.asarray(planes, dtype=np.float32)
        pixels = np.zeros((height, width, 4), dtype=np.uint8)
        _rasterizer()(width, height, points.ctypes.data, len(points), self._faces.ctypes.data,
                      self._palette.ctypes.data, len(self._faces), int(occlusion.constBits()),
                      planes.ctypes.data, len(planes), pixels.ctypes.data)
        image = QImage(pixels.data, width, height, width * 4, QImage.Format.Format_RGBA8888)
        painter.drawImage(QRectF(self.rect()), image)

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
        half = self.board.thickness_mm / 2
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
        front = plane(side * half)
        layer = 'F.Cu' if side == 1 else 'B.Cu'
        face = front.map(self._surfaces[layer])
        back_layer = 'B' if side == 1 else 'F'
        silk_layer = layer.replace('.Cu', '.SilkS')
        mask = pcb_layer_color(self.board, layer.replace('.Cu', '.Mask'))
        silk = pcb_layer_color(self.board, silk_layer)
        back = plane(-side * half).map(self._surfaces[f'{back_layer}.Cu'])
        painter.fillPath(back, pcb_layer_color(self.board, f'{back_layer}.Mask'))
        occluders = [(2, -side * half, back)]
        for index, (axis, value, sign) in enumerate((
            (1, bounds.top(), -1), (0, bounds.right(), 1),
            (1, bounds.bottom(), 1), (0, bounds.left(), -1),
        )):
            if (sy, cy)[axis] * sp * sign <= 1e-8:
                continue
            start, end = corners[index], corners[(index + 1) % 4]
            lower, upper = plane(-half), plane(half)
            wall = QPainterPath()
            wall.addPolygon(QPolygonF((lower.map(start), lower.map(end),
                                       upper.map(end), upper.map(start))))
            wall.closeSubpath()
            painter.fillPath(wall, QColor('#6f6443').darker(112 + index * 8))
            occluders.append((axis, value, wall))
        occluders.append((2, side * half, face))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor('#211f19'))
        painter.drawPolygon(QPolygonF(front.map(point) for point in corners))
        painter.fillPath(face, mask)
        for z, hole in self._blind_floors[layer]:
            floor = plane(z).map(hole).intersected(front.map(hole))
            painter.fillPath(floor, mask.darker(240))
            occluders.append((2, z, floor))
        painter.save()
        painter.setClipPath(face)
        for track_layer, track in self._tracks:
            if track_layer == layer:
                painter.fillPath(front.map(track), mask.lighter(120))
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
                painter.fillPath(front.map(placement.map(stroke.path())), silk)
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
                painter.fillPath(front.map(placement.map(label)), silk)
        painter.restore()

        for footprint in sorted(footprints, key=lambda fp: depth(fp.x_mm, fp.y_mm, half * side)):
            if footprint.model_3d is not None or not self.show_unmodelled:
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

        self._paint_models(painter, center, origin, scale, cy, sy, cp, sp, occluders)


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
