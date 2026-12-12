"""Editor PCB interno, deliberadamente pequeño: footprints y ratsnest."""
from __future__ import annotations

import math
import sys
from copy import deepcopy
from dataclasses import replace
from subprocess import TimeoutExpired

from PyQt6.QtCore import (
    QCoreApplication, QEvent, QIODevice, QLineF, QMarginsF, QPointF, QRectF, QSaveFile, QSizeF, Qt, QTimer, pyqtSignal,
)
from PyQt6.QtGui import (
    QAction, QBrush, QColor, QPainter, QPainterPath,
    QPageLayout, QPageSize, QPainterPathStroker, QPen, QTransform,
)
from PyQt6.QtPrintSupport import QPrinter
from PyQt6.QtWidgets import (
    QGraphicsEllipseItem, QGraphicsItem, QGraphicsLineItem, QGraphicsObject,
    QGraphicsRectItem, QGraphicsPathItem, QGraphicsScene, QGraphicsView,
    QHBoxLayout, QLabel, QPushButton, QInputDialog, QCheckBox, QComboBox,
    QColorDialog, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout,
    QFileDialog, QFrame, QLineEdit, QListWidget, QMenu, QMessageBox, QPlainTextEdit,
    QGridLayout,
    QScrollArea, QStyle, QTabWidget, QToolBar, QVBoxLayout, QWidget,
)

from nodalab.pcb import (
    PCB_CONNECTOR, PcbBoard, PcbFootprint, PcbNetRule, PcbPad, PcbText, PcbTrack, PcbVia,
    aligned_step_model, build_pcb_board, expanded_path, pad_shape, physical_footprints,
    silk_text_path, stroke_path, subtract_path, via_shape,
    footprint_names_for_type, footprint_pin_map, resolve_footprint, _silk_box,
)
from nodalab.pcb_autoroute import route_path
from nodalab.pcb_fabrication import (COPPER_SIDES, cnc_archive, electrical_test_netlist, fabrication_geometry,
                                     manufacturing_archive, mechanical_dxf, odb_archive, paint_transfer, step_assembly)
from nodalab.pcb_model import import_step
from nodalab.pcb_zones import PcbZone
from nodalab.pcb_stack import StackLayer, default_stack, via_span
from nodalab.pcb_routing import BGA_FOOTPRINT, bga_escape, import_bga, shove_tracks
from nodalab.pcb_pair import differential_tracks, track_lengths
from nodalab.pcb_high_speed import tuned_points
from nodalab.ui.pcb_impedance import PcbImpedanceDialog
from nodalab.ui.canvas_view import CanvasView
from nodalab.ui.monochrome_icons import line_icon
from nodalab.ui.printing import print_document
from nodalab.ui.pcb_preview import PcbPreview, PcbPreviewDialog, pcb_layer_color
from nodalab.ui.style import COLORS, format_si_value


def _color(name: str, fallback: str) -> QColor:
    return QColor(COLORS.get(name, fallback))


def _layer_color(layer: str, editor=None) -> QColor:
    return pcb_layer_color(editor.board if editor is not None else None, layer)


def _paint_copper(painter, path, color, outline=False):
    if outline:
        painter.setPen(QPen(color, 0))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(path)
    else:
        painter.fillPath(path, color)


class PcbScene(QGraphicsScene):
    """Escena PCB con cuadrícula y captura del modo de área."""

    def __init__(self, editor):
        super().__init__(editor)
        self.editor = editor
        self.unit = 'mm'
        self.grid_step_mm = 1.0

    def set_unit(self, unit: str):
        if unit in ('mm', 'in'):
            self.unit = unit
            self.update()

    def drawBackground(self, painter: QPainter, rect: QRectF):
        painter.fillRect(rect, _color('bg', '#101010'))
        if self.editor.board.outline is not None:
            side = 'B' if self.editor.active_layer.startswith('B.') else 'F'
            mask = f'{side}.Mask'
            material = (_layer_color(mask, self.editor).darker(185)
                        if self.editor.is_layer_visible(mask) else QColor('#33332e'))
            painter.fillRect(QRectF(*self.editor.board.outline), material)
        for island in self.editor._filled_zones:
            if self.editor.is_layer_visible(island.layer):
                color = _layer_color(island.layer, self.editor)
                color.setAlpha(105 if island.layer == self.editor.active_layer else 42)
                painter.fillPath(island.path(), color)
        for zone in self.editor.board.zones:
            if zone.keepout and self.editor.is_layer_visible(zone.layer):
                painter.fillPath(zone.outline(), QBrush(QColor('#8296a7'), Qt.BrushStyle.BDiagPattern))
        scale = abs(painter.worldTransform().m11())
        if not scale:
            return
        step = self.grid_step_mm
        while step * scale < 9:
            step *= 2
        grid = QColor('#879e92')
        grid.setAlpha(57)
        painter.setPen(QPen(grid, 0))
        painter.drawPoints([
            QPointF(x * step, y * step)
            for x in range(math.ceil(rect.left() / step), math.floor(rect.right() / step) + 1)
            for y in range(math.ceil(rect.top() / step), math.floor(rect.bottom() / step) + 1)
        ])

    def drawForeground(self, painter, rect):
        if self.editor._zone_config is None:
            return
        points = self.editor._zone_points + ([self.editor._zone_hover] if self.editor._zone_hover else [])
        if not points:
            return
        path = QPainterPath(QPointF(*points[0]))
        for point in points[1:]:
            path.lineTo(QPointF(*point))
        if len(points) > 2:
            path.closeSubpath()
        painter.strokePath(path, QPen(QColor('#66c5ed'), 0, Qt.PenStyle.DashLine))

    def mousePressEvent(self, event):
        if self.editor._zone_config is not None:
            if event.button() == Qt.MouseButton.LeftButton:
                self.editor._zone_click(event.scenePos())
            event.accept()
            return
        if self.editor._pending_via is not None:
            if event.button() == Qt.MouseButton.LeftButton:
                self.editor._place_pending_via(event.scenePos())
            elif event.button() == Qt.MouseButton.RightButton:
                self.editor.cancel_via()
            event.accept()
            return
        if self.editor._pending_connector is not None:
            if event.button() == Qt.MouseButton.LeftButton:
                name, nets = self.editor._pending_connector
                self.editor._pending_connector = None
                self.editor.add_output_connector(name, nets, event.scenePos())
            event.accept()
            return
        if self.editor.pair_gap is not None:
            if event.button() == Qt.MouseButton.LeftButton:
                self.editor._pair_click(event.scenePos())
            elif event.button() == Qt.MouseButton.RightButton:
                self.editor.cancel_pair()
            event.accept()
            return
        if self.editor.area_mode:
            self.editor._start_area(event.scenePos())
            event.accept()
            return
        if self.editor.route_mode:
            if event.button() == Qt.MouseButton.LeftButton:
                self.editor._route_click(event.scenePos())
            elif event.button() == Qt.MouseButton.RightButton:
                self.editor.cancel_route()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.editor._zone_config is not None:
            point = self.editor.snap_position(event.scenePos())
            self.editor._zone_hover = (point.x(), point.y())
            self.update()
            event.accept()
            return
        if self.editor.pair_gap is not None:
            self.editor._show_pair_guide(event.scenePos())
            event.accept()
            return
        if self.editor.area_mode:
            self.editor._update_area_preview(event.scenePos())
            event.accept()
            return
        if self.editor.route_mode:
            self.editor._update_route_preview(event.scenePos())
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self.editor._zone_config is not None:
            event.accept()
            return
        if self.editor.pair_gap is not None:
            event.accept()
            return
        if self.editor.area_mode:
            self.editor._finish_area(event.scenePos())
            event.accept()
            return
        if self.editor.route_mode:
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def mouseDoubleClickEvent(self, event):
        if self.editor._zone_config is not None:
            event.accept()
            return
        if (not self.editor.route_mode and not self.editor.area_mode
                and self.editor._pending_via is None):
            item = next((item for item in self.items(event.scenePos())
                         if isinstance(item, (PcbFootprintItem, PcbPadItem,
                                              PcbTrackItem, PcbViaItem, PcbTextItem))), None)
            if item is not None:
                self.editor.edit_properties(item)
                event.accept()
                return
        super().mouseDoubleClickEvent(event)

    def contextMenuEvent(self, event):
        if self.editor._zone_config is not None:
            self.editor.finish_zone()
            event.accept()
            return
        if self.editor._pending_via is not None:
            self.editor.cancel_via()
            event.accept()
            return
        if self.editor._pending_connector is not None:
            self.editor.cancel_output_connector()
            event.accept()
            return
        if self.editor.route_mode or self.editor.area_mode or self.editor.pair_gap is not None:
            event.ignore()
            return
        item = next((item for item in self.items(event.scenePos())
                     if isinstance(item, (PcbFootprintItem, PcbPadItem, PcbTrackItem, PcbViaItem))), None)
        menu = QMenu(self.views()[0] if self.views() else None)
        if item is None:
            pos = QPointF(event.scenePos())
            menu.addAction(self.tr('Add output connector…'),
                           lambda: self.editor.choose_output_connector(pos))
        elif isinstance(item, PcbTrackItem):
            if not item.isSelected():
                self.clearSelection()
                item.setSelected(True)
            pos = QPointF(event.scenePos())
            menu.addAction(self.tr('Tune trace length…'), lambda: self.editor.tune_selected(pos, item.track))
            if len(self.editor.selected_tracks()) == 2:
                menu.addAction(self.tr('Match selected trace lengths…'), self.editor.match_selected_lengths)
        elif isinstance(item, PcbViaItem):
            menu.addAction(self.tr('Change via span…'), lambda: self.editor.edit_via_span(item.via))
            menu.addAction(self.tr('Properties…'), lambda: self.editor.edit_properties(item))
        else:
            footprint = item.parentItem() if isinstance(item, PcbPadItem) else item
            self.clearSelection()
            footprint.setSelected(True)
            menu.addAction(self.tr('Properties…'), lambda: self.editor.edit_properties(footprint))
            menu.addAction(self.tr('3D model…') + '\tM', self.editor.edit_model_3d)
            if len(footprint.footprint.pads) >= 4 and all(pad.pad_type == 'smd' for pad in footprint.footprint.pads):
                menu.addAction(self.tr('Escape selected BGA…'), self.editor.escape_selected_bga)
        menu.exec(event.screenPos())
        event.accept()


class PcbView(CanvasView):
    """Vista PCB con zoom de rueda, Ctrl/⌘+rueda y pinch de trackpad."""

    _MIN_ZOOM = 0.2
    _MAX_ZOOM = 100.0

    def __init__(self, scene):
        super().__init__(scene)
        self._pan_last = None

    def _touch_can_drag(self):
        editor = self.scene().editor
        return (not editor.route_mode and editor.pair_gap is None
                and editor._pending_via is None and editor._zone_config is None)

    def _touch_can_double_tap(self):
        return self._touch_can_drag() and not self.scene().editor.area_mode

    def _cancel_touch_drag(self):
        if self.scene().editor.area_mode and not self.touch_pan:
            self.scene().editor.set_area_mode(False)

    def wheelEvent(self, event):
        modifiers = (Qt.KeyboardModifier.ControlModifier
                     | Qt.KeyboardModifier.MetaModifier)
        if event.modifiers() & modifiers:
            delta = event.angleDelta().y() or event.pixelDelta().y()
            if delta:
                self._zoom_at(1.15 ** (delta / 120), event.position())
                event.accept()
                return
        elif event.pixelDelta().isNull():
            delta = event.angleDelta().y()
            if delta:
                self._zoom_at(1.15 ** (delta / 120), event.position())
                event.accept()
                return
        super().wheelEvent(event)

    def viewportEvent(self, event):
        if (event.type() == QEvent.Type.NativeGesture
                and event.gestureType() == Qt.NativeGestureType.ZoomNativeGesture):
            self._zoom_at(1 + event.value(), event.position())
            event.accept()
            return True
        if (event.type() == QEvent.Type.NativeGesture
                and event.gestureType() == Qt.NativeGestureType.PanNativeGesture):
            self._pan_by(event.delta())
            event.accept()
            return True
        return super().viewportEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.MiddleButton:
            self._pan_last = event.position()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._pan_last is not None:
            self._pan_by(event.position() - self._pan_last)
            self._pan_last = event.position()
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.MiddleButton:
            self._pan_last = None
            self.unsetCursor()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event):
        editor = self.scene().editor
        if editor._zone_config is not None:
            if event.key() == Qt.Key.Key_Escape:
                editor.cancel_zone()
            elif event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                editor.finish_zone()
            elif event.key() in (Qt.Key.Key_Backspace, Qt.Key.Key_Delete):
                if editor._zone_points:
                    editor._zone_points.pop()
                    editor.scene.update()
            else:
                super().keyPressEvent(event)
            return
        if event.key() == Qt.Key.Key_Escape and editor._pending_connector is not None:
            editor.cancel_output_connector()
            event.accept()
            return
        if event.key() == Qt.Key.Key_Escape and editor._pending_via is not None:
            editor.cancel_via()
            event.accept()
            return
        if event.modifiers() == Qt.KeyboardModifier.NoModifier:
            if event.key() == Qt.Key.Key_V:
                editor.via_tool()
                event.accept()
                return
            if event.key() == Qt.Key.Key_M:
                editor.edit_model_3d()
                event.accept()
                return
            if event.key() == Qt.Key.Key_3:
                editor.show_3d()
                event.accept()
                return
        if event.key() == Qt.Key.Key_F and editor.flip_selected():
            event.accept()
            return
        if event.key() == Qt.Key.Key_R and editor.rotate_selected():
            event.accept()
            return
        if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            if editor.delete_selected():
                event.accept()
                return
        if editor.pair_gap is not None and event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            editor.backtrack_pair()
            event.accept()
            return
        if event.key() == Qt.Key.Key_Escape and editor.pair_gap is not None:
            editor.cancel_pair()
            event.accept()
            return
        if event.key() == Qt.Key.Key_Escape and editor.route_mode:
            editor.cancel_route()
            event.accept()
            return
        if event.key() == Qt.Key.Key_Escape and editor.area_mode:
            editor.set_area_mode(False)
            event.accept()
            return
        direction = {
            Qt.Key.Key_Left: (-1, 0),
            Qt.Key.Key_Right: (1, 0),
            Qt.Key.Key_Up: (0, -1),
            Qt.Key.Key_Down: (0, 1),
        }.get(event.key())
        if direction is not None and self.scene().editor.nudge_selected(*direction):
            event.accept()
            return
        super().keyPressEvent(event)


class PcbBoardAreaItem(QGraphicsRectItem):
    """Contorno definido por el usuario, sin relleno ni tamaño automático."""

    _HANDLE_SIZE = 2.4
    _MIN_SIZE = 2.0

    def __init__(self, outline, editor):
        x, y, width, height = outline
        super().__init__(0.0, 0.0, width, height)
        self.editor = editor
        self._resize_handle = None
        self._resize_start_pos = QPointF()
        self._resize_start_rect = QRectF()
        self._resize_start_scene_pos = QPointF()
        self._snap_ready = False
        self.setPos(x, y)
        self._snap_ready = True
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemSendsGeometryChanges)
        self.setPen(QPen(_layer_color('Edge.Cuts', editor), 0.15))
        self.setBrush(QBrush(Qt.BrushStyle.NoBrush))
        self.setZValue(3)
        self.setVisible(editor.is_layer_visible('Edge.Cuts'))

    def _handle_centers(self):
        rect = self.rect()
        center = rect.center()
        return {
            'nw': rect.topLeft(),
            'n': QPointF(center.x(), rect.top()),
            'ne': rect.topRight(),
            'e': QPointF(rect.right(), center.y()),
            'se': rect.bottomRight(),
            's': QPointF(center.x(), rect.bottom()),
            'sw': rect.bottomLeft(),
            'w': QPointF(rect.left(), center.y()),
        }

    def _handle_rects(self):
        half = self._HANDLE_SIZE / 2
        return [QRectF(center.x() - half, center.y() - half,
                       self._HANDLE_SIZE, self._HANDLE_SIZE)
                for center in self._handle_centers().values()]

    def _handle_at(self, point):
        if not self.isSelected():
            return None
        for name, center in self._handle_centers().items():
            if QRectF(center.x() - self._HANDLE_SIZE / 2,
                      center.y() - self._HANDLE_SIZE / 2,
                      self._HANDLE_SIZE, self._HANDLE_SIZE).contains(point):
                return name
        return None

    def boundingRect(self):
        half = self._HANDLE_SIZE / 2 + 1.0
        return self.rect().adjusted(-half, -half, half, half)

    def shape(self):
        border = QPainterPath()
        border.addRect(self.rect())
        stroker = QPainterPathStroker()
        stroker.setWidth(max(1.4, self.pen().widthF() + 1.0))
        result = stroker.createStroke(border)
        if self.isSelected():
            for handle_rect in self._handle_rects():
                result.addRect(handle_rect)
        return result

    def paint(self, painter, option, widget=None):
        painter.setPen(self.pen())
        painter.setBrush(self.brush())
        painter.drawRect(self.rect())
        if self.isSelected():
            painter.setPen(QPen(_color('component', '#f59e0b'), 0.4))
            painter.setBrush(QBrush(Qt.BrushStyle.NoBrush))
            for handle_rect in self._handle_rects():
                painter.drawRect(handle_rect)

    def mousePressEvent(self, event):
        self._drag_snapshot = self.editor.board.to_dict()
        handle = self._handle_at(event.pos())
        if handle is not None:
            self._resize_handle = handle
            self._resize_start_pos = self.pos()
            self._resize_start_rect = self.rect()
            self._resize_start_scene_pos = self.editor.snap_position(
                event.scenePos())
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._resize_handle is None:
            super().mouseMoveEvent(event)
            return

        delta = (self.editor.snap_position(event.scenePos())
                 - self._resize_start_scene_pos)
        start = self._resize_start_rect
        width = start.width()
        height = start.height()
        position = QPointF(self._resize_start_pos)
        handle = self._resize_handle
        if 'w' in handle:
            dx = min(delta.x(), start.width() - self._MIN_SIZE)
            position.setX(self._resize_start_pos.x() + dx)
            width = start.width() - dx
        elif 'e' in handle:
            width = max(self._MIN_SIZE, start.width() + delta.x())
        if 'n' in handle:
            dy = min(delta.y(), start.height() - self._MIN_SIZE)
            position.setY(self._resize_start_pos.y() + dy)
            height = start.height() - dy
        elif 's' in handle:
            height = max(self._MIN_SIZE, start.height() + delta.y())

        self.setPos(position)
        self.setRect(0.0, 0.0, width, height)
        self.editor._set_outline(
            (position.x(), position.y(), width, height), emit=False)
        self.update()
        event.accept()

    def mouseReleaseEvent(self, event):
        if self._resize_handle is not None:
            self._resize_handle = None
            self.editor._set_outline(
                (self.pos().x(), self.pos().y(), self.rect().width(),
                 self.rect().height()), emit=True)
            self.editor._record_move(getattr(self, '_drag_snapshot', None))
            self.update()
            event.accept()
            return
        super().mouseReleaseEvent(event)
        self.editor._record_move(getattr(self, '_drag_snapshot', None))

    def itemChange(self, change, value):
        if (change == QGraphicsItem.GraphicsItemChange.ItemPositionChange
                and getattr(self, '_snap_ready', False)):
            return self.editor.snap_position(value)
        result = super().itemChange(change, value)
        if change == QGraphicsItem.GraphicsItemChange.ItemPositionHasChanged:
            rect = self.rect()
            self.editor._set_outline(
                (value.x(), value.y(), rect.width(), rect.height()),
                emit=self._resize_handle is None)
        elif change == QGraphicsItem.GraphicsItemChange.ItemSelectedHasChanged:
            self.update()
        return result


class PcbTrackItem(QGraphicsPathItem):
    def __init__(self, track: PcbTrack, editor=None):
        self.track = track
        self.editor = editor
        path = QPainterPath()
        if track.points:
            path.moveTo(QPointF(*track.points[0]))
            for point in track.points[1:]:
                path.lineTo(QPointF(*point))
        super().__init__(path)
        pen = QPen(_layer_color(track.layer, editor), max(0.1, track.width_mm))
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        self.setPen(pen)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable)
        self.setZValue(1 if track.layer == 'F.Cu' else 0)
        self.setToolTip(f'{track.net} · {track.layer} · {track.width_mm:g} mm')
        if editor is not None:
            self.setVisible(editor.is_layer_visible(track.layer))

    def shape(self):
        stroker = QPainterPathStroker()
        stroker.setWidth(max(1.5, self.track.width_mm + 1.0))
        return stroker.createStroke(self.path())

    def boundingRect(self):
        return self.shape().boundingRect()

    def paint(self, painter, option, widget=None):
        if self.editor is not None and not self.isSelected():
            painter.setOpacity(self.editor.net_opacity(self.track.net))
        if self.isSelected() or self.track.net == getattr(self.editor, 'highlight_net', None):
            pen = QPen(QColor('#f2ce72') if self.isSelected() else QColor('#76e3c6'),
                       max(0.1, self.track.width_mm) + 0.35)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            painter.setPen(pen)
            painter.drawPath(self.path())
        _paint_copper(painter, stroke_path(self.track.points, self.track.width_mm),
                      _layer_color(self.track.layer, self.editor),
                      getattr(self.editor, 'outline_copper', False))
        if self.isSelected():
            painter.setBrush(QColor('#f2ce72'))
            for point in self.track.points:
                painter.drawEllipse(QPointF(*point), 0.22, 0.22)


class PcbViaItem(QGraphicsEllipseItem):
    def __init__(self, via: PcbVia, editor=None):
        diameter = max(0.1, via.diameter_mm)
        super().__init__(via.x_mm - diameter / 2,
                         via.y_mm - diameter / 2,
                         diameter, diameter)
        self.via = via
        self.editor = editor
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable)
        self.setZValue(2.5)
        self.setToolTip(f'{via.net} · {" ↔ ".join(via.layers)}\n'
                        f'Ø {via.diameter_mm:g} / drill {via.drill_mm:g} mm · {via.technology}')
        if editor is not None:
            self.setVisible(any(editor.is_layer_visible(layer)
                                for layer in via.layers))

    def paint(self, painter, option, widget=None):
        if self.editor is not None and not self.isSelected():
            painter.setOpacity(self.editor.net_opacity(self.via.net))
        rect = self.rect()
        painter.setPen(Qt.PenStyle.NoPen)
        if not self.via.copper_filled:
            painter.setBrush(QColor('#0d141d'))
            painter.drawEllipse(rect)
        painter.save()
        painter.setClipPath(via_shape(self.via))
        visible = [layer for layer in self.via.layers
                   if self.editor is None or self.editor.is_layer_visible(layer)]
        for index, layer in enumerate(visible):
            painter.setBrush(_layer_color(layer, self.editor))
            painter.drawPie(rect, index * 360 * 16 // len(visible),
                            360 * 16 // len(visible))
        painter.restore()
        if self.isSelected() or self.via.net == getattr(self.editor, 'highlight_net', None):
            painter.setPen(QPen(QColor('#f2ce72'), 0.15))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(rect.adjusted(-0.15, -0.15, 0.15, 0.15))


class PcbPadItem(QGraphicsPathItem):
    def __init__(self, pad, parent):
        super().__init__(pad_shape(pad, drilled=False), parent)
        self.pad = pad
        self.editor = parent.editor
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable)
        self.setPen(QPen(Qt.PenStyle.NoPen))
        self.setZValue(0.5)
        self.setToolTip(f'{parent.footprint.reference}.{pad.label or pad.number} · {pad.net}')
        self.sync_visibility()

    def copper_layers(self):
        return self.editor.board.pad_layers(self.parentItem().footprint, self.pad)

    def sync_visibility(self):
        self.setVisible(any(self.editor.is_layer_visible(layer)
                            or (layer in COPPER_SIDES and self.editor.is_layer_visible(layer.replace('.Cu', '.Mask')))
                            for layer in self.copper_layers()))
        self.update()

    def paint(self, painter, option, widget=None):
        if not self.isSelected():
            painter.setOpacity(self.editor.net_opacity(self.pad.net))
        visible = [layer for layer in self.copper_layers()
                   if self.editor.is_layer_visible(layer)]
        painter.setPen(Qt.PenStyle.NoPen)
        if self.pad.pad_type == 'npth':
            radius = self.pad.drill_mm / 2
            painter.setBrush(QColor('#151917'))
            if self.isSelected():
                painter.setPen(QPen(QColor('#f2ce72'), 0.16))
            painter.drawEllipse(QPointF(self.pad.x_mm, self.pad.y_mm), radius, radius)
            return
        if visible:
            layer = self.editor.active_layer if self.editor.active_layer in visible else visible[0]
            _paint_copper(painter, pad_shape(self.pad), _layer_color(layer, self.editor),
                          self.editor.outline_copper)
        for layer in self.copper_layers():
            mask = layer.replace('.Cu', '.Mask')
            if layer in COPPER_SIDES and self.editor.is_layer_visible(mask):
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.setPen(QPen(_layer_color(mask, self.editor), 0.052))
                painter.drawPath(self.path())
        if visible and self.pad.drill_mm > 0:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor('#151917'))
            painter.drawEllipse(QPointF(self.pad.x_mm, self.pad.y_mm),
                                self.pad.drill_mm / 2, self.pad.drill_mm / 2)
        if visible and self.editor.show_pad_numbers:
            self._paint_number(painter)
        if self.isSelected() or self.pad.net == self.editor.highlight_net:
            painter.setPen(QPen(QColor('#f2ce72') if self.isSelected()
                                else QColor('#76e3c6'), 0.16))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(self.path())

    def _paint_number(self, painter):
        size = (self.pad.drill_mm * 0.65 if self.pad.drill_mm else
                min(self.pad.width_mm, self.pad.height_mm) * 0.65)
        transform = painter.worldTransform()
        scale = math.hypot(transform.m11(), transform.m12())
        if size * scale < 7:
            return  # Keep unreadable annotations out of the zoomed-out view.
        path = silk_text_path(self.pad.label or str(self.pad.number), size)
        bounds = path.boundingRect()
        available = (self.pad.drill_mm if self.pad.drill_mm else self.pad.width_mm) * 0.8
        if bounds.width() > available:
            factor = available / bounds.width()
            path = QTransform.fromScale(factor, factor).map(path)
            bounds = path.boundingRect()
        center = transform.map(QPointF(self.pad.x_mm, self.pad.y_mm))
        painter.save()
        # Pad identifiers are editor annotations, readable from either board side.
        painter.resetTransform()
        painter.translate(center)
        painter.scale(scale, scale)
        painter.translate(-bounds.center())
        painter.fillPath(path, QColor('#e9eee6') if self.pad.drill_mm
                         or self.editor.outline_copper else QColor('#151b22'))
        painter.restore()


class PcbFootprintItem(QGraphicsObject):
    def __init__(self, footprint: PcbFootprint, editor):
        super().__init__()
        self.footprint = footprint
        self.editor = editor
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemSendsGeometryChanges)
        self.setPos(footprint.x_mm, footprint.y_mm)
        self.sync_transform()
        self._snap_ready = True
        self.setZValue(2)
        self.pad_items = [PcbPadItem(pad, self) for pad in footprint.pads]
        self.silkscreen_path = QPainterPath()
        self.silkscreen_path.setFillRule(Qt.FillRule.WindingFill)
        for graphic in footprint.silkscreen:
            self.silkscreen_path.addPath(graphic.path())
        for pad in footprint.pads:
            self.silkscreen_path = subtract_path(self.silkscreen_path,
                                                 expanded_path(pad_shape(pad, False), 0.2))
        self.setToolTip(f'{footprint.reference} · {footprint.footprint_name}\n'
                        'R: rotate · F: flip · double click: properties')

    def silk_layer(self):
        return self.footprint.side.replace('.Cu', '.SilkS')

    def sync_transform(self):
        transform = QTransform().rotate(self.footprint.angle)
        if self.footprint.side == 'B.Cu':
            transform.scale(-1, 1)
        self.setTransform(transform)

    def mousePressEvent(self, event):
        self._drag_snapshot = self.editor.board.to_dict()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        self.editor._record_move(getattr(self, '_drag_snapshot', None))
        self.editor.board_changed.emit(self.editor.board)
        self.editor._emit_selection()

    def _body_rect(self):
        rect = QRectF()
        for graphic in self.footprint.silkscreen:
            rect = rect.united(graphic.path().boundingRect())
        for pad in self.footprint.pads:
            rect = rect.united(pad_shape(pad, False).boundingRect())
        return rect if not rect.isNull() else QRectF(
            -self.footprint.width_mm / 2, -self.footprint.height_mm / 2,
            self.footprint.width_mm, self.footprint.height_mm)

    def _display_value(self):
        value = self.footprint.value
        # Legacy files retain their saved value; only the annotation is formatted.
        try:
            number, unit = value.split(maxsplit=1)
            if self.footprint.component_type in ('R', 'C', 'C_ELECTROLYTIC', 'C_CERAMIC', 'L', 'POT'):
                return format_si_value(float(number), unit)
            if unit in ('A', 'V', ''):
                float(number)
                return self.footprint.component_type
        except ValueError:
            pass
        return value

    def _label_paths(self):
        body = self._body_rect()
        for pad in self.footprint.pads:
            body = body.united(pad_shape(pad, drilled=False).boundingRect())
        paths = []
        for text, size, top in (
                (self.footprint.reference, 1.0, body.top() - 1.65),
                (self._display_value(), 0.7, body.bottom() + 0.65)):
            path = silk_text_path(text, size)
            rect = path.boundingRect()
            paths.append(QTransform().translate(-rect.center().x(),
                                                top - rect.top()).map(path))
        return paths

    def _label_rects(self):
        return [path.boundingRect() for path in self._label_paths()]

    def boundingRect(self) -> QRectF:
        rect = self._body_rect().adjusted(-0.5, -0.5, 0.5, 0.5)
        for label_rect in self._label_rects():
            rect = rect.united(label_rect)
        for pad in self.footprint.pads:
            rect = rect.united(pad_shape(pad, drilled=False).boundingRect())
        return rect.adjusted(-0.2, -0.2, 0.2, 0.2)

    def paint(self, painter: QPainter, option, widget=None):
        body = self._body_rect()
        selected = bool(option.state & QStyleState.State_Selected)
        courtyard_margin = max(0.0, self.footprint.courtyard_margin_mm)
        if courtyard_margin and selected:
            courtyard = body.adjusted(-courtyard_margin, -courtyard_margin,
                                      courtyard_margin, courtyard_margin)
            courtyard_pen = QPen(_color('wire', '#70a5ff'), 0.2,
                                 Qt.PenStyle.DashLine)
            painter.setPen(courtyard_pen)
            painter.setBrush(QBrush(Qt.BrushStyle.NoBrush))
            painter.drawRect(courtyard)

        if self.editor.is_layer_visible(self.silk_layer()):
            silk = _layer_color(self.silk_layer(), self.editor)
            painter.fillPath(self.silkscreen_path, silk)
            for index, path in enumerate(self._label_paths()):
                if index == 0 or self.editor.show_values:
                    color = QColor(silk)
                    if index == 1:
                        color.setAlpha(165)
                    painter.fillPath(path, color)

    def itemChange(self, change, value):
        if (change == QGraphicsItem.GraphicsItemChange.ItemPositionChange
                and getattr(self, '_snap_ready', False)):
            return self.editor.snap_position(value)
        result = super().itemChange(change, value)
        if change == QGraphicsItem.GraphicsItemChange.ItemPositionHasChanged:
            self.footprint.x_mm = value.x()
            self.footprint.y_mm = value.y()
            if self.scene() is not None:
                self.editor._queue_move_refresh()
        return result


class PcbTextItem(QGraphicsObject):
    def __init__(self, text: PcbText, editor):
        super().__init__()
        self.text_object = text
        self.editor = editor
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsMovable)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemIsSelectable)
        self.setFlag(QGraphicsItem.GraphicsItemFlag.ItemSendsGeometryChanges)
        self.setPos(text.x_mm, text.y_mm)
        transform = QTransform().rotate(text.angle)
        if text.layer.startswith('B.'):
            transform.scale(-1, 1)
        self.setTransform(transform)
        self._snap_ready = True
        self.setZValue(3)
        self.setVisible(editor.is_layer_visible(text.layer))

    def boundingRect(self):
        return silk_text_path(self.text_object.text, self.text_object.size_mm).boundingRect()

    def paint(self, painter, option, widget=None):
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        painter.fillPath(silk_text_path(self.text_object.text, self.text_object.size_mm),
                         QColor('#f2ce72') if selected
                         else _layer_color(self.text_object.layer, self.editor))

    def mousePressEvent(self, event):
        self._drag_snapshot = self.editor.board.to_dict()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        self.editor._record_move(getattr(self, '_drag_snapshot', None))
        self.editor.board_changed.emit(self.editor.board)
        self.editor._emit_selection()

    def itemChange(self, change, value):
        if (change == QGraphicsItem.GraphicsItemChange.ItemPositionChange
                and getattr(self, '_snap_ready', False)):
            return self.editor.snap_position(value)
        result = super().itemChange(change, value)
        if change == QGraphicsItem.GraphicsItemChange.ItemPositionHasChanged:
            self.text_object.x_mm = value.x()
            self.text_object.y_mm = value.y()
            if self.scene() is not None:
                self.editor._queue_move_refresh()
        return result


# Alias to keep the paint method readable.
QStyleState = QStyle.StateFlag


class PcbEditorWidget(QWidget):
    board_changed = pyqtSignal(object)
    footprint_selected = pyqtSignal(object)
    object_selected = pyqtSignal(object)
    route_mode_changed = pyqtSignal(bool)
    pair_mode_changed = pyqtSignal(bool)
    area_mode_changed = pyqtSignal(bool)
    layer_changed = pyqtSignal(str)
    route_status = pyqtSignal(str)
    _clipboard: list[dict] | None = None

    def __init__(self, source_scene=None, board: PcbBoard | None = None, parent=None):
        super().__init__(parent)
        self.setObjectName('pcb_workspace')
        self.source_scene = source_scene
        self.board = board if board is not None else build_pcb_board(source_scene)
        self._ratsnest: list[QGraphicsLineItem] = []
        self._connections = []
        self._footprint_items: dict[str, PcbFootprintItem] = {}
        self._move_refresh_timer = QTimer(self)
        self._move_refresh_timer.setSingleShot(True)
        self._move_refresh_timer.timeout.connect(self._refresh_moved_items)
        self._area_item: PcbBoardAreaItem | None = None
        self.area_mode = False
        self._area_start: QPointF | None = None
        self._area_preview: QGraphicsRectItem | None = None
        self._pending_connector = None
        self._pending_via = None
        self._zone_config = None
        self._zone_points = []
        self._zone_hover = None
        self._filled_zones = []
        self.unit = 'mm'
        self._undo_stack: list[dict] = []
        self._redo_stack: list[dict] = []
        self.snap_enabled = True
        self.route_mode = False
        self.pair_gap = None
        self._pair_pads = []
        self._pair_waypoints = []
        self._pair_guides = []
        self.active_layer = 'F.Cu'
        self.layer_visibility = {
            layer.name: layer.enabled for layer in self.board.layers
        }
        self.layer_visibility.setdefault('F.Cu', True)
        self.layer_visibility.setdefault('B.Cu', True)
        self.track_width_mm = 0.25
        self.highlight_net = None
        self.ratsnest_visible = True
        self.show_values = True
        self.show_pad_numbers = True
        self.outline_copper = False
        self._route_net = None
        self._route_points = []
        self._route_cursor = None
        self._route_preview = None
        self._shove_preview = []
        self._route_displacement = {}
        self._drc_markers = []
        self.violations = []

        self.setWindowTitle(self.tr('PCB Editor — NODALAB'))
        self.resize(1000, 700)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        status = QHBoxLayout()
        status.setContentsMargins(12, 3, 8, 3)
        self.layer_status = QLabel()
        self.layer_status.setObjectName('pcb_status')
        status.addWidget(self.layer_status)
        status.addStretch()
        self.connections_button = QPushButton()
        self.connections_button.clicked.connect(self._show_connections)
        status.addWidget(self.connections_button)

        self.scene = PcbScene(self)
        self.scene.selectionChanged.connect(self._emit_selection)
        self.view = PcbView(self.scene)
        self.view.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.view.setFrameShape(QFrame.Shape.NoFrame)
        self.view.setDragMode(QGraphicsView.DragMode.RubberBandDrag)
        self.view.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        canvas = self.canvas_layout = QHBoxLayout()
        canvas.setSpacing(0)
        canvas.addWidget(self.view, 1)
        panel = self.sidebar = QTabWidget()
        panel.setObjectName('pcb_inspector')
        panel.setDocumentMode(True)
        panel.setElideMode(Qt.TextElideMode.ElideRight)
        panel.setMinimumWidth(245)
        panel.setMaximumWidth(340)
        layers_page, view_page, drc_page = QWidget(), QWidget(), QWidget()
        self.board_page = QWidget()
        self.connections_page = QWidget()
        panel.addTab(self.connections_page, self.tr('Nets'))
        panel.addTab(layers_page, self.tr('Layers'))
        panel.addTab(view_page, self.tr('View'))
        panel.addTab(drc_page, self.tr('DRC'))
        panel.addTab(self.board_page, self.tr('Board'))
        controls = QVBoxLayout(self.connections_page)
        controls.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.info = QLabel()
        self.info.setObjectName('pcb_status')
        self.info.setTextFormat(Qt.TextFormat.PlainText)
        self.info.setWordWrap(True)
        controls.addWidget(self.info, 0, Qt.AlignmentFlag.AlignTop)
        self.connection_list = QListWidget()
        self.connection_list.setAccessibleName(self.tr('Unrouted connections'))
        self.connection_list.setWordWrap(True)
        self.connection_list.currentRowChanged.connect(self._focus_connection)
        self.connection_list.itemActivated.connect(
            lambda item: self._focus_connection(self.connection_list.row(item)))
        controls.addWidget(self.connection_list, 1)
        self.connections_complete = QLabel(self.tr('No unrouted connections'))
        self.connections_complete.setWordWrap(True)
        controls.addWidget(self.connections_complete, 0, Qt.AlignmentFlag.AlignTop)
        controls.addStretch()

        controls = QVBoxLayout(layers_page)
        self.layer_selector_label = QLabel(self.tr('Active layer'))
        controls.addWidget(self.layer_selector_label)
        self.layer_combo = QComboBox()
        self.layer_combo.addItems([layer.name for layer in self.board.layers])
        self.layer_combo.currentTextChanged.connect(self.set_active_layer)
        controls.addWidget(self.layer_combo)
        layer_scroll = QScrollArea()
        layer_scroll.setWidgetResizable(True)
        controls.addWidget(layer_scroll)
        self._layer_rows = layer_scroll
        self._rebuild_layer_controls()
        controls = QVBoxLayout(view_page)
        units = QComboBox()
        units.addItems(['mm', 'in'])
        units.setAccessibleName(self.tr('Units'))
        units.currentTextChanged.connect(self.set_unit)
        self.unit_combo = units
        controls.addWidget(QLabel(self.tr('Units')))
        controls.addWidget(units)
        controls.addWidget(QLabel(self.tr('Grid step (mm)')))
        self.grid_spin = QDoubleSpinBox()
        self.grid_spin.setDecimals(3)
        self.grid_spin.setRange(0.05, 10)
        self.grid_spin.setSingleStep(0.25)
        self.grid_spin.setValue(self.scene.grid_step_mm)
        self.grid_spin.valueChanged.connect(self.set_grid_step)
        controls.addWidget(self.grid_spin)
        self.ratsnest_check = QCheckBox(self.tr('Ratsnest'))
        self.ratsnest_check.setChecked(True)
        self.ratsnest_check.toggled.connect(self.set_ratsnest_visible)
        controls.addWidget(self.ratsnest_check)
        mirror = QCheckBox(self.tr('View from back'))
        mirror.toggled.connect(lambda enabled: self.view.scale(-1, 1))
        controls.addWidget(mirror)
        self.display_checks = {}
        for label, attr in ((self.tr('Pad numbers'), 'show_pad_numbers'),
                            (self.tr('Component values'), 'show_values'),
                            (self.tr('Copper outlines'), 'outline_copper')):
            check = QCheckBox(label)
            check.setChecked(getattr(self, attr))
            check.toggled.connect(lambda enabled, name=attr: self.set_display_option(name, enabled))
            self.display_checks[attr] = check
            controls.addWidget(check)
        properties = QPushButton(self.tr('Properties…'))
        properties.clicked.connect(lambda: self.edit_properties())
        controls.addWidget(properties)
        controls.addStretch()
        controls = QVBoxLayout(drc_page)
        drc = QPushButton(self.tr('Run basic DRC'))
        drc.clicked.connect(self.run_drc)
        controls.addWidget(drc)
        self.drc_summary = QLabel(self.tr('DRC not run'))
        self.drc_summary.setWordWrap(True)
        controls.addWidget(self.drc_summary)
        self.drc_list = QListWidget()
        self.drc_list.setWordWrap(True)
        self.drc_list.currentRowChanged.connect(self.select_violation)
        controls.addWidget(self.drc_list)
        self.board_warnings = QPlainTextEdit()
        self.board_warnings.setReadOnly(True)
        self.board_warnings.setMaximumHeight(130)
        controls.addWidget(self.board_warnings)
        board_controls = QVBoxLayout(self.board_page)
        self.outline_button = QPushButton(self.tr('Define PCB Area'))
        self.outline_button.setCheckable(True)
        self.outline_button.clicked.connect(self.set_area_mode)
        board_controls.addWidget(self.outline_button)
        regenerate = QPushButton(self.tr('Regenerate PCB'))
        regenerate.setEnabled(self.source_scene is not None)
        regenerate.clicked.connect(lambda: self._regenerate())
        board_controls.addWidget(regenerate)
        net_rules = QPushButton(self.tr('Net rules…'))
        net_rules.clicked.connect(self.edit_net_rules)
        board_controls.addWidget(net_rules)
        self.shove_enabled = QCheckBox(self.tr('Push and shove while routing'))
        self.shove_enabled.toggled.connect(lambda _: self._update_route_preview(self._route_cursor)
                                          if self._route_cursor is not None else None)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        board_controls.addWidget(scroll)
        body = QWidget()
        scroll.setWidget(body)
        board_controls = QVBoxLayout(body)
        board_controls.setContentsMargins(0, 0, 4, 0)
        board_controls.addWidget(self.shove_enabled)
        def heading(title):
            board_controls.addSpacing(6)
            board_controls.addWidget(QLabel(title, objectName='tool_section'))
        heading(self.tr('Stack and routing'))
        for title, method in ((self.tr('Physical stackup…'), self.edit_stackup),
                              (self.tr('Trace impedance…'), self.show_impedance),
                              (self.tr('Tune trace length…'), self.tune_selected),
                              (self.tr('Place laser microvia…'), lambda: self.via_tool('laser')),
                              (self.tr('Place laser stack…'), self.place_laser_stack_tool),
                              (self.tr('Import BGA footprint…'), self.import_bga_footprint),
                              (self.tr('Escape selected BGA…'), self.escape_selected_bga),
                              (self.tr('Add copper zone…'), self.start_zone),
                              (self.tr('Manage copper zones…'), self.manage_zones)):
            if method == self.import_bga_footprint:
                heading(self.tr('BGA'))
            elif method == self.start_zone:
                heading(self.tr('Copper zones'))
            button = QPushButton(title)
            button.clicked.connect(lambda checked=False, action=method: action())
            board_controls.addWidget(button)
        heading(self.tr('Board elements'))
        add_text = QPushButton(self.tr('Add silkscreen text'))
        add_text.clicked.connect(self.add_silkscreen_text)
        board_controls.addWidget(add_text)
        add_connector = QPushButton(self.tr('Add output connector…'))
        add_connector.clicked.connect(lambda: self.choose_output_connector())
        board_controls.addWidget(add_connector)
        board_controls.addStretch()
        canvas.addWidget(panel)
        root.addLayout(canvas, 1)
        root.addLayout(status)

        self.select_action = QAction(line_icon('select'), self.tr('Select'), self)
        self.select_action.setCheckable(True)
        self.select_action.setChecked(True)
        self.select_action.triggered.connect(
            lambda: (self.cancel_pair(), self.set_route_mode(False), self.set_area_mode(False)))
        if parent is None:
            toolbar = QToolBar(self.tr('PCB editing'), self)
            toolbar.setMovable(False)
            toolbar.addAction(self.select_action)
            for title, callback in (
                    ('Rotate', self.rotate_selected), ('Flip', self.flip_selected),
                    ('Duplicate', self.duplicate_selected), ('Delete', self.delete_selected),
                    ('Differential pair', self.start_pair), ('Place Via', self.via_tool),
                    ('Autoroute', self.autoroute_from_toolbar), ('Fit board', self.fit_board),
                    ('3D View', self.show_3d)):
                action = toolbar.addAction(self.tr(title))
                action.triggered.connect(lambda checked=False, fn=callback: fn())
            root.insertWidget(0, toolbar)
        self.board_changed.connect(self._invalidate_drc)
        self._draw_board()

    def edit_model_3d(self):
        footprints = self._selected_footprints()
        if len(footprints) != 1:
            self.route_status.emit(self.tr('Select one footprint to assign a 3D model.'))
            return
        footprint = footprints[0]
        old = footprint.model_3d
        model = old
        dialog = QDialog(self)
        dialog.setWindowTitle(self.tr('3D model · {reference}').format(reference=footprint.reference))
        dialog.resize(820, 400)
        root = QVBoxLayout(dialog)
        content = QHBoxLayout()
        root.addLayout(content, 1)
        layout = QVBoxLayout()
        content.addLayout(layout)
        sample = replace(footprint)
        placement = sample.transform()
        bounds = placement.mapRect(QRectF(-sample.width_mm / 2, -sample.height_mm / 2,
                                          sample.width_mm, sample.height_mm))
        for pad in sample.pads:
            bounds = bounds.united(placement.map(pad_shape(pad, drilled=False)).boundingRect())
        bounds.adjust(-2, -2, 2, 2)
        coupon = PcbBoard(footprints=[sample], layers=self.board.layers,
                          outline=(bounds.x(), bounds.y(), bounds.width(), bounds.height()))
        preview = PcbPreview(coupon, dialog, show_unmodelled=False)
        if sample.side == 'B.Cu':
            preview.view_side(True)
        preview_panel = QVBoxLayout()
        content.addLayout(preview_panel, 1)
        preview_panel.addWidget(preview, 1)
        views = QHBoxLayout()
        preview_panel.addLayout(views)
        for text, back in (('Front', False), ('Back', True)):
            button = QPushButton(QCoreApplication.translate('PcbPreviewDialog', text))
            button.clicked.connect(lambda checked=False, side=back: preview.view_side(side))
            views.addWidget(button)
        views.addStretch()
        file_row = QHBoxLayout()
        filename = QLineEdit(old.name if old else '')
        filename.setReadOnly(True)
        filename.setAccessibleName(self.tr('STEP model'))
        file_row.addWidget(filename)
        browse = QPushButton(self.tr('Choose STEP…'))
        file_row.addWidget(browse)
        layout.addLayout(file_row)

        def choose():
            nonlocal model
            path, _ = QFileDialog.getOpenFileName(
                dialog, self.tr('Choose STEP model'), '', self.tr('STEP files (*.step *.stp *.STEP *.STP)'))
            if path:
                try:
                    model = import_step(path)
                except (ValueError, OSError, RuntimeError, TimeoutExpired) as error:
                    QMessageBox.warning(dialog, self.tr('Could not import 3D model'), str(error))
                    return
                filename.setText(model.name)
                filename.setToolTip(path)
                filename.setCursorPosition(0)
                aligned = aligned_step_model(model, footprint.footprint_name)
                if aligned is not model:
                    for row, pose in zip(fields, (aligned.offset, aligned.rotation)):
                        for field, value in zip(row, pose):
                            blocked = field.blockSignals(True)
                            field.setValue(value)
                            field.blockSignals(blocked)
                remove_button.setEnabled(True)
                refresh_preview()

        def remove():
            nonlocal model
            model = None
            filename.clear()
            filename.setToolTip('')
            remove_button.setEnabled(False)
            refresh_preview()

        def refresh_preview():
            sample.model_3d = replace(
                model, offset=tuple(field.value() for field in fields[0]),
                rotation=tuple(field.value() for field in fields[1]),
            ) if model is not None else None
            preview.refresh_models()

        browse.clicked.connect(choose)
        grid = QGridLayout()
        fields = []
        for index, (title, values, limit) in enumerate((
                (self.tr('Offset (mm)'), old.offset if old else (0, 0, 0), 1000),
                (self.tr('Rotation (°)'), old.rotation if old else (0, 0, 0), 360))):
            grid.addWidget(QLabel(title), index + 1, 0)
            row = []
            for axis, value in enumerate(values, 1):
                field = QDoubleSpinBox()
                field.setAccessibleName(f'{title} {"XYZ"[axis - 1]}')
                field.setRange(-limit, limit)
                field.setDecimals(3)
                field.setValue(value)
                field.valueChanged.connect(refresh_preview)
                grid.addWidget(field, index + 1, axis)
                row.append(field)
            fields.append(row)
        for index, axis in enumerate('XYZ', 1):
            grid.addWidget(QLabel(axis), 0, index)
        layout.addLayout(grid)
        layout.addStretch()
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok |
                                   QDialogButtonBox.StandardButton.Cancel)
        remove_button = buttons.addButton(self.tr('Remove model'), QDialogButtonBox.ButtonRole.ResetRole)
        remove_button.setEnabled(old is not None)
        remove_button.clicked.connect(remove)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        root.addWidget(buttons)
        if not dialog.exec():
            return
        model = sample.model_3d
        if model != old:
            self._push_undo()
            footprint.model_3d = model
            self.board_changed.emit(self.board)

    def print_copper(self):
        try:
            geometry = fabrication_geometry(self.board, finished=True)
        except ValueError as error:
            QMessageBox.warning(self, self.tr('Could not print PCB'), self.tr(str(error)))
            return
        bounds = geometry[0]
        options = int(self.active_layer == 'B.Cu')
        if sys.platform != 'darwin':
            options = self._copper_print_options(options)
            if options is None:
                return
        printer = QPrinter(QPrinter.PrinterMode.HighResolution)
        printer.setPageOrientation(QPageLayout.Orientation.Landscape
                                   if bounds.width() > bounds.height()
                                   else QPageLayout.Orientation.Portrait)
        printer.setColorMode(QPrinter.ColorMode.GrayScale)
        artwork = QPageSize(QSizeF(bounds.width() + 2, bounds.height() + 2),
                            QPageSize.Unit.Millimeter, '', QPageSize.SizeMatchPolicy.ExactMatch)
        pdf_layout = QPageLayout(artwork, QPageLayout.Orientation.Portrait, QMarginsF())
        def render_copper(target, selection):
            self._render_copper(target, geometry, COPPER_SIDES[selection & 1],
                                bool(selection & 2), bool(selection & 4))

        print_document(self, printer, render_copper, self.tr('Print PCB'),
                       actual_size=True, pdf_layout=pdf_layout, copper_options=options)

    def _copper_print_options(self, options):
        dialog = QDialog(self)
        dialog.setWindowTitle(self.tr('Print PCB'))
        form = QFormLayout(dialog)
        layer = QComboBox()
        layer.addItems(list(COPPER_SIDES))
        layer.setCurrentIndex(options & 1)
        mirror = QCheckBox(self.tr('Mirror horizontally'))
        include_outline = QCheckBox(self.tr('Include board outline'))
        form.addRow(self.tr('Copper layer'), layer)
        form.addRow(mirror)
        form.addRow(include_outline)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Cancel)
        buttons.addButton(self.tr('Continue'), QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return None
        return (layer.currentIndex() | (2 if mirror.isChecked() else 0)
                | (4 if include_outline.isChecked() else 0))

    def _render_copper(self, printer, geometry, layer, mirror, include_outline):
        bounds = geometry[0]
        scale = printer.resolution() / 25.4
        page = printer.pageLayout().paintRectPixels(printer.resolution())
        if bounds.width() * scale > page.width() or bounds.height() * scale > page.height():
            raise ValueError(self.tr('The PCB does not fit at 1:1. Choose a larger paper size.'))
        painter = QPainter()
        if not painter.begin(printer):
            raise RuntimeError(self.tr('Could not start printing'))
        try:
            # The native paint device origin is already at the printable margin.
            painter.translate(page.width() / 2, page.height() / 2)
            painter.scale(scale, scale)
            painter.translate(-bounds.center())
            paint_transfer(painter, geometry, layer, mirror, include_outline)
        finally:
            painter.end()

    def _zone_settings(self, zone=None):
        nets = sorted(self.board.pads_by_net().keys() | {item.net for item in
                      (*self.board.tracks, *self.board.vias, *self.board.zones)
                      if item.net not in ('', '?')})
        dialog = QDialog(self)
        dialog.setWindowTitle(self.tr('Copper zone'))
        form = QFormLayout(dialog)
        net = QComboBox()
        net.addItems(nets)
        if zone:
            net.setCurrentText(zone.net)
        elif self.highlight_net in nets:
            net.setCurrentText(self.highlight_net)
        layer = QComboBox()
        layer.addItems(self.board.copper_layers)
        layer.setCurrentText(zone.layer if zone else self.active_layer)
        gap = QDoubleSpinBox()
        spoke = QDoubleSpinBox()
        priority = QDoubleSpinBox()
        for field, minimum, maximum, value in (
            (gap, 0, 100, zone.gap if zone else .25),
            (spoke, .01, 100, zone.spoke_width if zone else .35),
        ):
            field.setDecimals(3)
            field.setRange(minimum, maximum)
            field.setValue(value)
            field.setSuffix(' mm')
        priority.setDecimals(0)
        priority.setRange(-999, 999)
        priority.setValue(zone.priority if zone else 0)
        thermal = QCheckBox(self.tr('Thermal relief'))
        thermal.setChecked(zone.thermal if zone else True)
        islands = QCheckBox(self.tr('Remove copper without same-net contact'))
        islands.setChecked(zone.remove_islands if zone else False)
        keepout = QCheckBox(self.tr('Copper keepout'))
        keepout.setChecked(zone.keepout if zone else not nets)
        keepout.setEnabled(bool(nets))
        for widget in (net, gap, spoke, priority, thermal, islands):
            widget.setEnabled(not keepout.isChecked())
            keepout.toggled.connect(lambda enabled, field=widget: field.setEnabled(not enabled))
        form.addRow(keepout)
        for title, widget in ((self.tr('Net'), net), (self.tr('Copper layer'), layer),
                              (self.tr('Clearance'), gap), (self.tr('Spoke width'), spoke),
                              (self.tr('Priority'), priority)):
            form.addRow(title, widget)
        form.addRow(thermal)
        form.addRow(islands)
        delete = QCheckBox(self.tr('Delete this zone'))
        if zone is not None:
            form.addRow(delete)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok |
                                   QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return None
        return {
            'net': '?' if keepout.isChecked() else net.currentText(),
            'keepout': keepout.isChecked(), 'layer': layer.currentText(), 'gap': gap.value(),
            'spoke_width': spoke.value(), 'priority': int(priority.value()),
            'thermal': thermal.isChecked(), 'remove_islands': islands.isChecked(),
            'delete': delete.isChecked(),
        }

    def start_zone(self):
        if self.board.outline is None:
            self.route_status.emit(self.tr('Define the PCB area first.'))
            return
        settings = self._zone_settings()
        if settings is None:
            return
        settings.pop('delete')
        self.set_route_mode(False)
        self.set_area_mode(False)
        self.cancel_pair()
        self._pending_connector = None
        self.cancel_zone()
        self.set_active_layer(settings['layer'])
        self._zone_config = settings
        self.view.set_touch_pan(False)
        self.view.setMouseTracking(True)
        self.view.setFocus()
        self.route_status.emit(self.tr('Click zone vertices. Enter or right-click closes it. Esc cancels.'))

    def _zone_click(self, position):
        point = self.snap_position(position)
        xy = (point.x(), point.y())
        if not self._zone_points or self._zone_points[-1] != xy:
            self._zone_points.append(xy)
            self.scene.update()

    def finish_zone(self):
        if self._zone_config is None:
            return False
        try:
            zone = PcbZone(points=tuple(self._zone_points), **self._zone_config)
            if zone.outline().simplified().boundingRect().isEmpty():
                raise ValueError(self.tr('Draw a zone with a nonzero area.'))
            self.board.zones.append(zone)
            try:
                self.board.zone_islands()
            finally:
                self.board.zones.pop()
        except ValueError as error:
            self.route_status.emit(str(error))
            return False
        self._push_undo()
        self.board.zones.append(zone)
        self.cancel_zone()
        self.refresh_ratsnest()
        self.board_changed.emit(self.board)
        return True

    def cancel_zone(self):
        if self._zone_config is not None:
            self._zone_config = None
            self._zone_points.clear()
            self._zone_hover = None
            self.view.setMouseTracking(self.route_mode)
            self.scene.update()

    def manage_zones(self):
        if not self.board.zones:
            self.route_status.emit(self.tr('There are no copper zones to edit'))
            return
        names = [f'{index + 1}. {self.tr("Copper keepout") if zone.keepout else zone.net} · {zone.layer}'
                 for index, zone in enumerate(self.board.zones)]
        name, accepted = QInputDialog.getItem(self, self.tr('Manage copper zones'),
                                             self.tr('Zone'), names, 0, False)
        if not accepted:
            return
        index = names.index(name)
        old = self.board.zones[index]
        changes = self._zone_settings(old)
        if changes is None:
            return
        self._push_undo()
        if changes.pop('delete'):
            self.board.zones.pop(index)
        else:
            self.board.zones[index] = replace(old, **changes)
        self.refresh_ratsnest()
        self.board_changed.emit(self.board)

    def selected_tracks(self):
        return [item.track for item in self.scene.selectedItems() if isinstance(item, PcbTrackItem)]

    def show_impedance(self):
        tracks = self.selected_tracks()
        layer = tracks[0].layer if len(tracks) == 1 else self.active_layer
        width = tracks[0].width_mm if len(tracks) == 1 else self.track_width_mm
        PcbImpedanceDialog(self.board, layer, width, self).exec()

    def edit_via_span(self, via):
        if via.copper_filled:
            self.route_status.emit(self.tr('Replace the filled stack to change its layer span.'))
            return
        endpoints = self._choose_via_span(technology=via.technology)
        if endpoints is None:
            return
        span, _ = via_span(self.board.copper_layers, *endpoints)
        try:
            self.apply_properties(via, {'layers': span})
        except ValueError as error:
            QMessageBox.warning(self, self.tr('Via span'), self.tr(str(error)))

    def import_bga_footprint(self):
        title = self.tr('Import BGA footprint')
        if self.board.outline is None:
            self.route_status.emit(self.tr('Define the PCB area first.'))
            return
        filename, _ = QFileDialog.getOpenFileName(
            self, self.tr('Import ball mapping (ball, x_mm, y_mm, net)'), '', 'CSV (*.csv)')
        if not filename:
            return
        reference, accepted = QInputDialog.getText(self, title, self.tr('PCB reference'))
        if not accepted:
            return
        reference = reference.strip().upper()
        if not reference.isascii() or not reference.isalnum() or len(reference) > 6 or any(
                fp.reference == reference for fp in self.board.footprints):
            QMessageBox.warning(self, title, self.tr('Use a unique reference of up to six ASCII letters or digits.'))
            return
        diameter, accepted = QInputDialog.getDouble(
            self, title, self.tr('Land diameter (mm)'), .40, .05, 2., 3)
        if not accepted:
            return
        try:
            with open(filename, encoding='utf-8-sig', newline='') as mapping:
                footprint = import_bga(mapping, reference, diameter, QRectF(*self.board.outline).center())
        except (OSError, UnicodeError, ValueError) as error:
            QMessageBox.warning(self, title, self.tr(str(error)))
            return
        self._push_undo()
        self.board.footprints.append(footprint)
        self._draw_board(fit=False)
        self._footprint_items[reference].setSelected(True)
        self.board_changed.emit(self.board)

    def escape_selected_bga(self):
        selected = self._selected_objects()
        item = selected[0] if len(selected) == 1 else None
        if isinstance(item, PcbPadItem):
            item = item.parentItem()
        if not isinstance(item, PcbFootprintItem):
            self.route_status.emit(self.tr('Select one BGA footprint.'))
            return
        footprint = item.footprint
        title = self.tr('Escape selected BGA')
        destinations = [layer for layer in self.board.copper_layers if layer != footprint.side]
        destination, accepted = QInputDialog.getItem(
            self, title, self.tr('Escape layer'), destinations, 0, False)
        if not accepted:
            return
        technologies = [self.tr('Dogbone with mechanical via'), self.tr('Dogbone with laser microvia')]
        if destination not in (self.board.copper_layers[0], self.board.copper_layers[-1]):
            technologies.append(self.tr('Filled and capped laser via in pad'))
        choice, accepted = QInputDialog.getItem(
            self, title, self.tr('Via technology'), technologies, 0, False)
        if not accepted:
            return
        technique = technologies.index(choice)
        technology = 'mechanical' if technique == 0 else 'laser'
        in_pad = technique == 2
        try:
            tracks, vias, failures = bga_escape(self.board, footprint, destination, technology,
                                                 self.track_width_mm, in_pad=in_pad)
        except ValueError as error:
            QMessageBox.warning(self, title, self.tr(str(error)))
            return
        if tracks:
            count = len(tracks) if in_pad else len(tracks) // 2
            summary = self.tr('Routed {count} balls to the edge of the footprint.').format(count=count)
        else:
            summary = self.tr('No new BGA routes fit the current rules.')
        if failures:
            summary += '\n' + self.tr('Unrouted balls: {balls}').format(balls=', '.join(failures))
        if not tracks:
            QMessageBox.information(self, title, summary)
            return
        if failures and QMessageBox.question(self, title, summary + '\n' +
                self.tr('Keep the successful routes?')) != QMessageBox.StandardButton.Yes:
            return
        self._push_undo()
        self.board.tracks.extend(tracks)
        self.board.vias.extend(vias)
        self._draw_board(fit=False)
        self.board_changed.emit(self.board)
        self.route_status.emit(summary)

    def match_selected_lengths(self):
        tracks = self.selected_tracks()
        if len(tracks) != 2 or tracks[0].net == tracks[1].net:
            self.route_status.emit(self.tr('Select two traces on different nets.'))
            return
        lengths = track_lengths(tracks)
        shorter = 0 if lengths[0] < lengths[1] else 1
        if abs(lengths[0] - lengths[1]) < .001:
            self.route_status.emit(self.tr('Selected trace lengths already match.'))
            return
        self.tune_selected(track=tracks[shorter], target=max(lengths))

    def tune_selected(self, position=None, track=None, target=None):
        if track is None:
            tracks = self.selected_tracks()
            if len(tracks) != 1:
                self.route_status.emit(self.tr('Select one trace to tune its length.'))
                return
            track = tracks[0]
        segment = None
        if position is not None:
            p = (position.x(), position.y())

            def distance(line):
                a, b = line
                x, y = b[0] - a[0], b[1] - a[1]
                square = x * x + y * y
                fraction = max(0., min(1., ((p[0] - a[0]) * x + (p[1] - a[1]) * y) / square)) if square else 0.
                return math.dist(p, (a[0] + fraction * x, a[1] + fraction * y))

            segments = tuple(zip(track.points, track.points[1:]))
            segment = min(range(len(segments)), key=lambda i: distance(segments[i]))
        length, = track_lengths([track])
        dialog = QDialog(self)
        dialog.setWindowTitle(self.tr('Tune trace length'))
        form = QFormLayout(dialog)
        form.addRow(self.tr('Current length'), QLabel(f'{length:.3f} mm'))
        desired = QDoubleSpinBox()
        desired.setDecimals(6)
        desired.setRange(length, max(10000., length + 100.))
        desired.setSuffix(' mm')
        desired.setValue(length + 1. if target is None else target)
        amplitude = QDoubleSpinBox()
        amplitude.setDecimals(3)
        amplitude.setRange(.001, 500.)
        amplitude.setValue(2.)
        amplitude.setSuffix(' mm')
        form.addRow(self.tr('Target length'), desired)
        form.addRow(self.tr('Maximum excursion'), amplitude)
        status = QLabel()
        status.setWordWrap(True)
        form.addRow(status)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok |
                                   QDialogButtonBox.StandardButton.Cancel)
        form.addRow(buttons)

        def apply():
            try:
                points = tuned_points(self.board, track, desired.value(), amplitude.value(), segment)
                self.apply_properties(track, {'points': points})
            except ValueError as error:
                status.setText(self.tr(str(error)))
                return
            actual, = track_lengths([track])
            self.route_status.emit(self.tr('Trace length: {value:.3f} mm').format(value=actual))
            dialog.accept()

        buttons.accepted.connect(apply)
        buttons.rejected.connect(dialog.reject)
        dialog.exec()

    def edit_stackup(self):
        count, accepted = QInputDialog.getInt(
            self, self.tr('Physical stackup'), self.tr('Copper layers'),
            len(self.board.copper_layers), 2, 16)
        if not accepted:
            return
        existing = {layer.name: layer for layer in self.board.stackup}
        spec = (self.board.stackup if count == len(self.board.copper_layers) else
                tuple(layer if index % 2 else existing.get(layer.name, layer)
                      for index, layer in enumerate(default_stack(count))))
        dialog = QDialog(self)
        dialog.setWindowTitle(self.tr('Physical stackup'))
        body = QVBoxLayout(dialog)
        fields = QFormLayout()
        scroll = QScrollArea()
        rows = QWidget()
        rows.setLayout(fields)
        scroll.setWidget(rows)
        scroll.setWidgetResizable(True)
        body.addWidget(scroll)
        entries = []
        for layer in spec:
            row = QHBoxLayout()
            material = QLineEdit(layer.material)
            material.setAccessibleName(self.tr('Material'))
            thickness = QDoubleSpinBox()
            thickness.setAccessibleName(self.tr('Thickness'))
            thickness.setDecimals(6)
            thickness.setRange(.001, 100)
            thickness.setValue(layer.thickness)
            thickness.setSuffix(' mm')
            row.addWidget(material, 1)
            row.addWidget(thickness)
            fields.addRow(layer.name, row)
            permittivity = None
            if not layer.name.endswith('.Cu'):
                permittivity = QDoubleSpinBox()
                permittivity.setRange(0, 100)
                permittivity.setDecimals(3)
                permittivity.setSpecialValueText(self.tr('Unknown'))
                permittivity.setPrefix('εr ')
                permittivity.setAccessibleName(self.tr('Relative permittivity'))
                permittivity.setValue(layer.relative_permittivity or 0)
                row.addWidget(permittivity)
            entries.append((layer.name, material, thickness, permittivity))
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok |
                                   QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        body.addWidget(buttons)
        dialog.resize(450, 460)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        stack = tuple(StackLayer(name, material.text().strip(), thickness.value(),
                                 (permittivity.value() or None) if permittivity else None)
                      for name, material, thickness, permittivity in entries)
        snapshot = self.board.to_dict()
        try:
            self.board.set_stackup(stack)
        except ValueError as error:
            QMessageBox.warning(self, dialog.windowTitle(), self.tr(str(error)))
            return
        self._push_undo(snapshot)
        self.set_route_mode(False)
        self.cancel_pair()
        self.layer_visibility = {layer.name: layer.enabled for layer in self.board.layers}
        self._rebuild_layer_controls()
        self._draw_board(fit=False)
        self.board_changed.emit(self.board)

    def edit_net_rules(self):
        rules = self.board.rules
        nets = sorted(rules.net_rules.keys() | self.board.pads_by_net().keys() | {
            item.net for item in (*self.board.tracks, *self.board.vias) if item.net not in ('', '?')})
        if not nets:
            self.route_status.emit(self.tr('Define a net before editing its rules'))
            return
        dialog = QDialog(self)
        dialog.setWindowTitle(self.tr('Net rules'))
        form = QFormLayout(dialog)
        net = QComboBox()
        net.addItems(nets)
        if self.highlight_net in nets:
            net.setCurrentText(self.highlight_net)
        form.addRow(self.tr('Net'), net)
        override = QCheckBox(self.tr('Use rules for this net'))
        form.addRow(override)
        fields = []
        for title, minimum in ((self.tr('Copper clearance'), rules.clearance_mm),
                               (self.tr('Minimum track width'), rules.min_track_width_mm),
                               (self.tr('Minimum drill'), rules.min_drill_mm)):
            field = QDoubleSpinBox()
            field.setDecimals(4)
            field.setRange(max(.0001, minimum), 10000)
            field.setSuffix(' mm')
            form.addRow(title, field)
            fields.append(field)

        def load():
            values = rules.for_net(net.currentText())
            override.setChecked(net.currentText() in rules.net_rules)
            for field, value in zip(fields, values):
                field.setValue(value)
                field.setEnabled(override.isChecked())

        net.currentTextChanged.connect(load)
        for field in fields:
            override.toggled.connect(field.setEnabled)
        load()
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok |
                                   QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        name = net.currentText()
        rule = PcbNetRule(*(field.value() for field in fields)) if override.isChecked() else None
        if rule == rules.net_rules.get(name):
            return
        self._push_undo()
        if rule is None:
            del rules.net_rules[name]
        else:
            rules.net_rules[name] = rule
        self.refresh_ratsnest()
        self.board_changed.emit(self.board)

    def export_cnc(self):
        self._export_fabrication(self.tr('Export for CNC…'), 'pcb-cnc.zip',
                                 lambda: cnc_archive(fabrication_geometry(self.board)))

    def export_gerber(self):
        self._export_fabrication(self.tr('Export Gerber and Excellon…'), 'pcb-fabrication.zip',
                                 lambda: manufacturing_archive(self.board))

    def export_ipc356(self):
        self._export_fabrication(self.tr('Export IPC-D-356A…'), 'pcb-test.d356',
                                 lambda: electrical_test_netlist(self.board), suffix='d356')

    def export_step(self):
        missing = [fp.reference for fp in self.board.footprints if fp.model_3d is None]
        if missing:
            message = self.tr('The STEP includes the board and assigned models. '
                              'These footprints have no model: {refs}. Continue?')
            if QMessageBox.question(self, self.tr('Export STEP assembly…'),
                                    message.format(refs=', '.join(missing))) != QMessageBox.StandardButton.Yes:
                return
        self._export_fabrication(self.tr('Export STEP assembly…'), 'pcb-assembly.step',
                                 lambda: step_assembly(self.board), suffix='step')

    def export_odb(self):
        self._export_fabrication(self.tr('Export ODB++…'), 'pcb-odb.tgz',
                                 lambda: odb_archive(self.board), suffix='tgz')

    def export_dxf(self):
        self._export_fabrication(self.tr('Export mechanical DXF…'), 'pcb-mechanical.dxf',
                                 lambda: mechanical_dxf(self.board), suffix='dxf')

    def _export_fabrication(self, title, default_name, build_file, suffix='zip'):
        dialog = QFileDialog(self, title)
        dialog.setAcceptMode(QFileDialog.AcceptMode.AcceptSave)
        dialog.setNameFilter({
            'tgz': self.tr('ODB++ archive (*.tgz)'),
            'd356': self.tr('IPC-D-356A netlist (*.d356)'),
            'step': self.tr('STEP assembly (*.step)'),
            'dxf': self.tr('DXF drawing (*.dxf)'),
            'zip': self.tr('CAM archive (*.zip)'),
        }[suffix])
        dialog.setDefaultSuffix(suffix)
        dialog.selectFile(default_name)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        path = dialog.selectedFiles()[0]
        try:
            data = build_file()
        except (ValueError, RuntimeError) as error:
            QMessageBox.warning(self, title, self.tr(str(error)))
            return
        output = QSaveFile(path)
        if (not output.open(QIODevice.OpenModeFlag.WriteOnly)
                or output.write(data) != len(data) or not output.commit()):
            QMessageBox.warning(self, title, output.errorString())

    def export_bom(self):
        path, _ = QFileDialog.getSaveFileName(
            self, self.tr('Export BOM…'), 'bom.csv', self.tr('CSV files (*.csv)'))
        if not path:
            return

        data = self.board.bom_csv().encode('utf-8-sig')
        output = QSaveFile(path)
        if (not output.open(QIODevice.OpenModeFlag.WriteOnly)
                or output.write(data) != len(data) or not output.commit()):
            QMessageBox.warning(self, self.tr('Could not export BOM'), output.errorString())

    def showEvent(self, event):
        super().showEvent(event)
        if not getattr(self, '_fitted_on_show', False):
            self._fitted_on_show = True
            QTimer.singleShot(0, self.fit_board)

    def set_display_option(self, name, enabled):
        if name not in ('show_pad_numbers', 'show_values', 'outline_copper'):
            raise ValueError('Unknown display option')
        setattr(self, name, bool(enabled))
        check = self.display_checks[name]
        check.blockSignals(True)
        check.setChecked(enabled)
        check.blockSignals(False)
        self.scene.update()

    def fit_board(self):
        bounds = (QRectF(*self.board.outline) if self.board.outline
                  else self.scene.itemsBoundingRect())
        if bounds.isEmpty():
            bounds = self.scene.sceneRect()
        margin = max(2.0, max(bounds.width(), bounds.height()) * 0.07)
        self.view.fitInView(bounds.adjusted(-margin, -margin, margin, margin),
                            Qt.AspectRatioMode.KeepAspectRatio)

    def show_3d(self):
        PcbPreviewDialog(self.board, self).exec()

    def _push_undo(self, snapshot=None):
        self._undo_stack.append(self.board.to_dict() if snapshot is None else snapshot)
        self._undo_stack = self._undo_stack[-50:]
        self._redo_stack.clear()

    def _record_move(self, snapshot):
        if snapshot is not None and snapshot != self.board.to_dict():
            self._push_undo(snapshot)

    def apply_properties(self, obj, values):
        """Aplica una edición atómica y deshacible; también usada por las pruebas."""
        objects = (self.board.footprints + self.board.tracks + self.board.vias
                   + self.board.texts + [pad for fp in self.board.footprints for pad in fp.pads])
        if not any(current is obj for current in objects):
            raise ValueError('Object is no longer in this board; select it again')
        if isinstance(obj, PcbPad) and 'net' in values:
            if 'net' not in self.property_names(obj):
                raise ValueError('The net comes from the schematic')
            values = dict(values, net=values['net'].strip())
        if isinstance(obj, PcbVia) and obj.copper_filled and any(
                getattr(obj, name) != value for name, value in values.items() if hasattr(obj, name)):
            raise ValueError(self.tr('Replace the filled stack to change its geometry.'))
        footprint_changed = (isinstance(obj, PcbFootprint)
                             and values.get('footprint_name', obj.footprint_name) != obj.footprint_name)
        if footprint_changed:
            name = values['footprint_name']
            if name not in footprint_names_for_type(obj.component_type):
                raise ValueError('Incompatible footprint')
            spec = resolve_footprint(obj.component_type, name)
            old_spec = resolve_footprint(obj.component_type, obj.footprint_name)
            old_map = footprint_pin_map(obj.component_type, old_spec)
            new_map = footprint_pin_map(obj.component_type, spec)
            pad_nets = {pad.number: pad.net for pad in obj.pads}
            if set(pad_nets) != set(range(1, len(old_map) + 1)):
                raise ValueError('Pad numbers do not match; map pins before replacing')
            nets = {pin: pad_nets[index] for index, pin in enumerate(old_map, 1) if pin}
            if set(nets) != set(new_map) - {0}:
                raise ValueError('Pad numbers do not match; map pins before replacing')
            values = dict(values, width_mm=spec.width_mm, height_mm=spec.height_mm,
                          silkscreen=list(spec.silkscreen) or [_silk_box(spec.width_mm, spec.height_mm)], pads=[
                              PcbPad(index, net=nets.get(pin, '?'), **vars(pad))
                              for index, (pin, pad) in enumerate(zip(new_map, spec.pads), 1)])
            if obj.model_3d is not None and not any((*obj.model_3d.offset, *obj.model_3d.rotation)):
                values['model_3d'] = aligned_step_model(obj.model_3d, name)
        candidate = deepcopy(obj)
        for name, value in values.items():
            if not hasattr(candidate, name):
                raise ValueError(f'Unknown property: {name}')
            if isinstance(value, (int, float)) and not math.isfinite(value):
                raise ValueError('Coordinates and dimensions must be finite')
            setattr(candidate, name, value)
        for name in ('width_mm', 'height_mm', 'diameter_mm', 'size_mm'):
            if hasattr(candidate, name) and getattr(candidate, name) <= 0:
                raise ValueError('Dimensions must be positive')
        if isinstance(candidate, PcbFootprint) and candidate.side not in COPPER_SIDES:
            raise ValueError('Invalid footprint side')
        if isinstance(candidate, PcbPad):
            if (candidate.drill_mm < 0
                    or candidate.drill_mm >= min(candidate.width_mm, candidate.height_mm)
                    or (candidate.pad_type == 'tht'
                        and candidate.drill_mm < self.board.rules.drill_for(candidate.net))
                    or (candidate.pad_type == 'smd' and candidate.drill_mm != 0)):
                raise ValueError('Invalid pad drill / annular ring')
        if isinstance(candidate, PcbTrack):
            if (len(candidate.points) < 2
                    or any(len(point) != 2 or not all(math.isfinite(v) for v in point)
                           for point in candidate.points)
                    or stroke_path(candidate.points, candidate.width_mm).isEmpty()):
                raise ValueError('A track needs at least two distinct finite vertices')
        if isinstance(candidate, (PcbTrack, PcbVia)):
            copper = [entry for entry in self.board.copper_items(include_zones=False) if entry[0] is not obj]
            drills = [entry for entry in self.board.drill_holes() if entry[0] is not obj]
            error = self.board.routing_error(candidate, copper, drills=drills)
            if error:
                raise ValueError(error)
        replacements = physical_footprints(candidate) if footprint_changed else [candidate]
        if len(replacements) > 1:
            existing_references = {fp.reference for fp in self.board.footprints if fp is not obj}
            if any(fp.reference in existing_references for fp in replacements):
                raise ValueError(self.tr('The primary or secondary terminal reference already exists.'))
        self.cancel_route(announce=False)
        self._push_undo()
        if len(replacements) > 1:
            index = next(i for i, footprint in enumerate(self.board.footprints) if footprint is obj)
            self.board.footprints[index:index + 1] = replacements
            obj = replacements[0]
        else:
            for name, value in values.items():
                setattr(obj, name, value)
        if footprint_changed:
            warning = self.tr('Footprint changed: verify terminal mapping and run DRC; copper has not moved.')
            if warning not in self.board.warnings:
                self.board.warnings.append(warning)
        self._draw_board(fit=False)
        self.board_changed.emit(self.board)
        for item in self.scene.items():
            if any(getattr(item, attr, None) is obj for attr in
                   ('footprint', 'pad', 'track', 'via', 'text_object')):
                item.setSelected(True)
                break
        return True

    def property_names(self, obj):
        if isinstance(obj, PcbFootprint):
            return ('footprint_name', 'x_mm', 'y_mm', 'angle', 'value', 'side')
        if isinstance(obj, PcbPad):
            editable = ('x_mm', 'y_mm', 'width_mm', 'height_mm', 'drill_mm', 'shape')
            if any(fp.component_type in (PCB_CONNECTOR, BGA_FOOTPRINT) and any(pad is obj for pad in fp.pads)
                   for fp in self.board.footprints):
                return ('net', *editable)
            return editable
        if isinstance(obj, PcbTrack):
            return ('width_mm', 'layer', 'points')
        if isinstance(obj, PcbVia):
            return ('x_mm', 'y_mm', 'diameter_mm', 'drill_mm')
        return ('text', 'x_mm', 'y_mm', 'angle', 'size_mm', 'layer')

    def property_field(self, obj, name):
        value = getattr(obj, name)
        if name == 'net':
            field = self._connector_net_field(value)
        elif name in ('side', 'layer', 'shape', 'footprint_name'):
            field = QComboBox()
            field.addItems(list(footprint_names_for_type(obj.component_type))
                           if name == 'footprint_name' else
                           ['circle', 'rect', 'oval', 'roundrect'] if name == 'shape'
                           else list(COPPER_SIDES) if name == 'side'
                           else self.board.copper_layers if isinstance(obj, PcbTrack)
                           else list(self.layer_visibility))
            if field.findText(value) < 0:
                field.addItem(value)
            field.setCurrentText(value)
            if name == 'footprint_name':
                field.setToolTip(self.tr('Verify numbered terminals and dimensions. Copper is not moved. '
                                        'Regeneration uses the schematic footprint assignment.'))
        elif name == 'points':
            field = QPlainTextEdit('\n'.join(f'{x:g}, {y:g}' for x, y in value))
            field.setToolTip(self.tr('One vertex per line: X, Y (mm)'))
        elif isinstance(value, (int, float)):
            field = QDoubleSpinBox()
            field.setDecimals(4)
            field.setRange(-100000, 100000)
            field.setValue(value)
            field.setKeyboardTracking(False)
            field.setSuffix(' mm' if name.endswith('_mm') else '°' if name == 'angle' else '')
        else:
            field = QLineEdit(value)
        field.setObjectName(name)
        return field

    def edit_properties(self, item=None):
        selected = self._selected_objects()
        item = item or (selected[0] if len(selected) == 1 else None)
        if item is None:
            self.route_status.emit(self.tr('Select one object to edit'))
            return False
        obj = next(getattr(item, name) for name in (
            'footprint', 'pad', 'track', 'via', 'text_object') if hasattr(item, name))
        dialog = QDialog(self)
        dialog.setWindowTitle(self.tr('PCB properties · mm'))
        layout = QFormLayout(dialog)
        fields = {}
        if hasattr(obj, 'net') and 'net' not in self.property_names(obj):
            layout.addRow(self.tr('Net (from schematic)'), QLabel(obj.net))
        if isinstance(obj, PcbFootprint):
            layout.addRow(self.tr('Footprint'), QLabel(f'{obj.reference} · {obj.footprint_name}'))
        elif isinstance(obj, PcbPad):
            layout.addRow(self.tr('Pad number'), QLabel(str(obj.number)))
        for name in self.property_names(obj):
            field = self.property_field(obj, name)
            fields[name] = field
            field.setObjectName(name)
            layout.addRow(name.replace('_mm', ' (mm)').replace('_', ' '), field)
        error_label = QLabel()
        error_label.setWordWrap(True)
        layout.addRow(error_label)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok |
                                   QDialogButtonBox.StandardButton.Cancel)

        def accept():
            try:
                values = {}
                for name, field in fields.items():
                    if isinstance(field, QDoubleSpinBox):
                        values[name] = field.value()
                    elif isinstance(field, QComboBox):
                        values[name] = field.currentText()
                    elif isinstance(field, QPlainTextEdit):
                        values[name] = [tuple(float(v.strip()) for v in line.split(','))
                                        for line in field.toPlainText().splitlines() if line.strip()]
                    else:
                        values[name] = field.text()
                self.apply_properties(obj, values)
            except (ValueError, TypeError) as exc:
                error_label.setText(str(exc))
                return
            dialog.accept()

        buttons.accepted.connect(accept)
        buttons.rejected.connect(dialog.reject)
        layout.addRow(buttons)
        return dialog.exec() == QDialog.DialogCode.Accepted

    def _invalidate_drc(self, board=None):
        for marker in self._drc_markers:
            self.scene.removeItem(marker)
        self._drc_markers.clear()
        self.violations.clear()
        self.drc_list.clear()
        self.drc_summary.setText(self.tr('DRC needs update'))

    def run_drc(self):
        self._invalidate_drc()
        self.violations = self.board.check_drc()
        for violation in self.violations:
            self.drc_list.addItem(f'{violation.code}: {violation.message}')
        errors = sum(v.severity == 'error' for v in self.violations)
        self.drc_summary.setText(self.tr('{errors} errors · {warnings} warnings').format(
            errors=errors, warnings=len(self.violations) - errors))
        return self.violations

    def select_violation(self, index):
        for marker in self._drc_markers:
            self.scene.removeItem(marker)
        self._drc_markers.clear()
        if not 0 <= index < len(self.violations):
            return
        self.scene.clearSelection()
        targets = {id(obj) for obj in self.violations[index].objects}
        rect = QRectF()
        for item in self.scene.items():
            if any(id(getattr(item, name, None)) in targets
                   for name in ('pad', 'track', 'via')):
                item.setSelected(True)
                bounds = item.sceneBoundingRect().adjusted(-0.4, -0.4, 0.4, 0.4)
                marker = self.scene.addRect(bounds, QPen(QColor('#ff5470'), 0.15))
                marker.setZValue(5)
                marker.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
                self._drc_markers.append(marker)
                rect = rect.united(bounds)
        if not rect.isNull():
            self.view.ensureVisible(rect, 30, 30)

    def _restore(self, snapshot):
        board = PcbBoard.from_dict(snapshot)
        if board is None:
            return False
        self.cancel_route(announce=False)
        self.board = board
        self.layer_visibility = {
            layer.name: layer.enabled for layer in self.board.layers
        }
        self.layer_visibility.setdefault('F.Cu', True)
        self.layer_visibility.setdefault('B.Cu', True)
        self._rebuild_layer_controls()
        self.board_changed.emit(self.board)
        self._draw_board()
        return True

    def undo(self):
        if not self._undo_stack:
            return False
        self._redo_stack.append(self.board.to_dict())
        return self._restore(self._undo_stack.pop())

    def redo(self):
        if not self._redo_stack:
            return False
        self._undo_stack.append(self.board.to_dict())
        return self._restore(self._redo_stack.pop())

    def _selected_footprints(self):
        return [item.footprint for item in self.scene.selectedItems()
                if isinstance(item, PcbFootprintItem)]

    def _selected_objects(self):
        return [item for item in self.scene.selectedItems()
                if isinstance(item, (PcbFootprintItem, PcbTrackItem,
                                     PcbViaItem, PcbTextItem, PcbPadItem))]

    def _emit_selection(self):
        selected = self._selected_objects()
        if selected:
            self.connection_list.setCurrentRow(-1)
        footprint = (selected[0].footprint
                     if len(selected) == 1
                     and isinstance(selected[0], PcbFootprintItem)
                     else None)
        selected_object = None
        if len(selected) == 1:
            item = selected[0]
            for attribute in ('footprint', 'track', 'via', 'text_object', 'pad'):
                selected_object = getattr(item, attribute, None)
                if selected_object is not None:
                    break
        self.footprint_selected.emit(footprint)
        self.object_selected.emit(selected_object)
        self.set_highlight_net(
            getattr(selected_object, 'net', None)
            if isinstance(selected_object, (PcbTrack, PcbVia, PcbPad)) else None)

    def set_highlight_net(self, net):
        self.highlight_net = net if net not in (None, '', '?') else None
        for item in self._footprint_items.values():
            item.update()
            for pad_item in item.pad_items:
                pad_item.update()
        for item in self.scene.items():
            if isinstance(item, (PcbTrackItem, PcbViaItem)):
                item.update()
        for line in self._ratsnest:
            line.setOpacity(self.net_opacity(line.data(0)))

    def net_opacity(self, net):
        return 0.32 if self.highlight_net and net != self.highlight_net else 1.0

    def delete_selected(self):
        selected = [item for item in self._selected_objects()
                    if not isinstance(item, PcbPadItem)]
        if not selected:
            return False
        self._push_undo()
        footprints = [item.footprint for item in selected
                      if isinstance(item, PcbFootprintItem)]
        tracks = {id(item.track) for item in selected
                  if isinstance(item, PcbTrackItem)}
        selected_vias = [item.via for item in selected if isinstance(item, PcbViaItem)]
        vias = {id(via) for via in selected_vias}
        for via in selected_vias:
            for neighbor in self.board.vias:
                if id(neighbor) not in vias and self.board._shared_stack_interface(via, neighbor):
                    vias.add(id(neighbor))
                    selected_vias.append(neighbor)
        texts = {id(item.text_object) for item in selected
                 if isinstance(item, PcbTextItem)}
        footprint_ids = {id(footprint) for footprint in footprints}
        self.board.footprints = [
            footprint for footprint in self.board.footprints
            if id(footprint) not in footprint_ids
        ]
        self.board.tracks = [
            track for track in self.board.tracks
            if id(track) not in tracks
        ]
        self.board.vias = [
            via for via in self.board.vias
            if id(via) not in vias
        ]
        self.board.texts = [
            text for text in self.board.texts
            if id(text) not in texts
        ]
        self._draw_board(fit=False)
        self.board_changed.emit(self.board)
        return True

    def add_silkscreen_text(self):
        text, accepted = QInputDialog.getText(
            self, self.tr('Add silkscreen text'), self.tr('Text:'))
        text = text.strip()
        if not accepted or not text:
            return False
        outline = self.board.outline or (0.0, 0.0,
                                         self.board.width_mm,
                                         self.board.height_mm)
        x, y, width, height = outline
        self._push_undo()
        layer = self.active_layer if self.active_layer.endswith('SilkS') else 'F.SilkS'
        self.board.texts.append(PcbText(text, x + width / 2, y + height / 2, layer))
        self._draw_board(fit=False)
        self.board_changed.emit(self.board)
        return True

    def _connector_net_field(self, current=''):
        field = QComboBox()
        field.setEditable(True)
        field.addItems(['', *sorted(self.board.pads_by_net())])
        field.setCurrentText(current if current != '?' else '')
        return field

    def choose_output_connector(self, position=None):
        dialog = QDialog(self)
        dialog.setWindowTitle(self.tr('Add output connector…'))
        layout = QFormLayout(dialog)
        package = QComboBox()
        package.addItems(footprint_names_for_type(PCB_CONNECTOR))
        layout.addRow(self.tr('Footprint'), package)
        fields = []
        for index in range(4):
            field = self._connector_net_field()
            fields.append(field)
            layout.addRow(self.tr('Net on pin {number}').format(number=index + 1), field)

        def show_pins():
            spec = resolve_footprint(PCB_CONNECTOR, package.currentText())
            for index, field in enumerate(fields):
                layout.setRowVisible(field, index < len(spec.pads))

        package.currentTextChanged.connect(show_pins)
        show_pins()
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok |
                                   QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addRow(buttons)
        if not dialog.exec():
            return False
        name = package.currentText()
        spec = resolve_footprint(PCB_CONNECTOR, name)
        nets = [field.currentText().strip() for field in fields[:len(spec.pads)]]
        self.cancel_pair()
        self.set_route_mode(False)
        self.set_area_mode(False)
        if position is not None:
            return self.add_output_connector(name, nets, position)
        self._pending_connector = (name, nets)
        self.view.setFocus()
        self.route_status.emit(self.tr('Click the board to place the connector. Esc cancels.'))
        return True

    def cancel_output_connector(self):
        self._pending_connector = None
        self.route_status.emit(self.tr('Connector placement cancelled'))

    def add_output_connector(self, name, nets, position):
        if name not in footprint_names_for_type(PCB_CONNECTOR):
            return False
        spec = resolve_footprint(PCB_CONNECTOR, name)
        if len(nets) != len(spec.pads):
            return False
        position = self.snap_position(position)
        references = {fp.reference for fp in self.board.footprints}
        reference = self._connector_reference(references)
        footprint = PcbFootprint(
            reference, PCB_CONNECTOR, '', name, position.x(), position.y(),
            0, spec.width_mm, spec.height_mm,
            [PcbPad(number, net=net.strip(), **vars(pad))
             for number, (pad, net) in enumerate(zip(spec.pads, nets), 1)],
            silkscreen=list(spec.silkscreen),
        )
        self._push_undo()
        self.board.footprints.append(footprint)
        self._draw_board(fit=False)
        self._footprint_items[reference].setSelected(True)
        self.board_changed.emit(self.board)
        self.route_status.emit(self.tr('Connector placed: {reference}').format(reference=reference))
        return True

    @staticmethod
    def _connector_reference(references):
        return next(f'J{i}' for i in range(1, len(references) + 2)
                    if f'J{i}' not in references)

    def copy_selected(self):
        selected = self._selected_footprints()
        if not selected:
            return False
        payload = PcbBoard(footprints=selected).to_dict()['footprints']
        type(self)._clipboard = deepcopy(payload)
        return True

    def cut_selected(self):
        if not self.copy_selected():
            return False
        self._push_undo()
        selected = {id(footprint) for footprint in self._selected_footprints()}
        self.board.footprints = [fp for fp in self.board.footprints
                                 if id(fp) not in selected]
        self._draw_board()
        self.board_changed.emit(self.board)
        return True

    def paste(self):
        if not type(self)._clipboard:
            return False
        pasted = PcbBoard.from_dict({'footprints': type(self)._clipboard})
        if pasted is None:
            return False
        self._push_undo()
        existing = {fp.reference for fp in self.board.footprints}
        for footprint in pasted.footprints:
            base = f'{footprint.reference}_copy'
            reference = base
            suffix = 2
            while reference in existing:
                reference = f'{base}{suffix}'
                suffix += 1
            footprint.reference = reference
            footprint.x_mm += 5.0
            footprint.y_mm += 5.0
            existing.add(reference)
            self.board.footprints.append(footprint)
        self._draw_board()
        self.board_changed.emit(self.board)
        return True

    def duplicate_selected(self):
        return self.copy_selected() and self.paste()

    def rotate_selected(self, delta=90):
        items = [item for item in self.scene.selectedItems()
                 if isinstance(item, PcbFootprintItem)]
        if not items:
            return False
        self._push_undo()
        for item in items:
            item.footprint.angle = (item.footprint.angle + delta) % 360
            item.sync_transform()
        self.update_scene_rect()
        self.refresh_ratsnest()
        self._update_info()
        self.board_changed.emit(self.board)
        return True

    def snap_position(self, position):
        if not self.snap_enabled:
            return position
        step = self.scene.grid_step_mm
        return QPointF(round(position.x() / step) * step,
                       round(position.y() / step) * step)

    def set_snap_enabled(self, enabled: bool):
        self.snap_enabled = bool(enabled)

    def nudge_selected(self, dx: int, dy: int):
        items = [item for item in self.scene.selectedItems()
                 if isinstance(item, PcbFootprintItem)]
        if not items:
            return False
        step = self.scene.grid_step_mm
        self._push_undo()
        for item in items:
            item.setPos(item.pos() + QPointF(dx * step, dy * step))
        self.board_changed.emit(self.board)
        return True

    def set_active_layer(self, layer: str):
        if self.pair_gap is not None and layer != self.active_layer:
            self.cancel_pair()
        if self._route_net is not None and layer != self.active_layer:
            self.route_status.emit(self.tr('Use V to change copper layer through a via'))
            self.layer_changed.emit(self.active_layer)
            self._sync_layer_controls()
            return False
        if layer in self.layer_visibility and layer != self.active_layer:
            if self.route_mode and layer not in self.board.copper_layers:
                self.set_route_mode(False)
            self.active_layer = layer
            self.layer_changed.emit(layer)
            self._sync_layer_controls()
            self.scene.update()
            self._update_info()
        return True

    def is_layer_visible(self, layer: str) -> bool:
        return self.layer_visibility.get(layer, True)

    def set_layer_visible(self, layer: str, visible: bool):
        if layer not in self.layer_visibility:
            return
        visible = bool(visible)
        self.layer_visibility[layer] = visible
        for board_layer in self.board.layers:
            if board_layer.name == layer:
                board_layer.enabled = visible
                break
        if not visible and layer == self.active_layer:
            self.cancel_route()
        self._apply_layer_visibility()
        self._sync_layer_controls()
        self.board_changed.emit(self.board)

    def _apply_layer_visibility(self):
        for item in self.scene.items():
            if isinstance(item, PcbTrackItem):
                item.setVisible(self.is_layer_visible(item.track.layer))
            elif isinstance(item, PcbViaItem):
                item.setVisible(any(self.is_layer_visible(name)
                                    for name in item.via.layers))
            elif isinstance(item, PcbFootprintItem):
                item.setVisible(
                    self.is_layer_visible(item.silk_layer())
                    or any(self.is_layer_visible(layer)
                           or (layer in COPPER_SIDES and self.is_layer_visible(layer.replace('.Cu', '.Mask')))
                           for pad in item.footprint.pads
                           for layer in self.board.pad_layers(item.footprint, pad)))
                item.update()
            elif isinstance(item, PcbPadItem):
                item.sync_visibility()
            elif isinstance(item, PcbTextItem):
                item.setVisible(self.is_layer_visible(item.text_object.layer))
            elif isinstance(item, PcbBoardAreaItem):
                item.setVisible(self.is_layer_visible('Edge.Cuts'))
        self.refresh_ratsnest()

    def _rebuild_layer_controls(self):
        names = [layer.name for layer in self.board.layers]
        self.layer_combo.blockSignals(True)
        self.layer_combo.clear()
        self.layer_combo.addItems(names)
        if self.active_layer not in names:
            self.active_layer = 'F.Cu'
        self.layer_combo.setCurrentText(self.active_layer)
        self.layer_combo.blockSignals(False)
        rows = QWidget()
        controls = QVBoxLayout(rows)
        controls.setContentsMargins(0, 0, 0, 0)
        self.layer_checks = {}
        self.layer_color_buttons = {}
        for layer in self.board.layers:
            row = QHBoxLayout()
            check = QCheckBox(layer.name)
            check.setChecked(layer.enabled)
            check.toggled.connect(lambda visible, name=layer.name:
                                  self.set_layer_visible(name, visible))
            self.layer_checks[layer.name] = check
            row.addWidget(check, 1)
            color = QPushButton()
            color.setFixedSize(25, 20)
            color.setToolTip(self.tr('Layer color: ') + layer.name)
            color.setAccessibleName(color.toolTip())
            color.clicked.connect(lambda checked=False, name=layer.name:
                                  self.choose_layer_color(name))
            self.layer_color_buttons[layer.name] = color
            row.addWidget(color)
            controls.addLayout(row)
        controls.addStretch()
        self._layer_rows.setWidget(rows)

    def _sync_layer_controls(self):
        self.layer_combo.blockSignals(True)
        self.layer_combo.setCurrentText(self.active_layer)
        self.layer_combo.blockSignals(False)
        for name, check in self.layer_checks.items():
            check.blockSignals(True)
            check.setChecked(self.is_layer_visible(name))
            check.blockSignals(False)
            self.layer_color_buttons[name].setStyleSheet(
                f'background: {_layer_color(name, self).name()}; border: 0;')

    def choose_layer_color(self, layer):
        color = QColorDialog.getColor(_layer_color(layer, self), self)
        if color.isValid():
            self._push_undo()
            next(entry for entry in self.board.layers if entry.name == layer).color = color.name()
            self._sync_layer_controls()
            if self._area_item is not None:
                self._area_item.setPen(QPen(_layer_color('Edge.Cuts', self), 0.15))
            self.scene.update()
            self.board_changed.emit(self.board)

    def set_grid_step(self, step):
        if math.isfinite(step) and 0.05 <= step <= 10:
            self.scene.grid_step_mm = step
            self.grid_spin.blockSignals(True)
            self.grid_spin.setValue(step)
            self.grid_spin.blockSignals(False)
            self.scene.update()
            self._update_info()

    def flip_selected(self):
        items = [item for item in self.scene.selectedItems()
                 if isinstance(item, PcbFootprintItem)]
        if not items:
            return False
        self._push_undo()
        for item in items:
            item.footprint.side = ('B.Cu' if item.footprint.side == 'F.Cu'
                                   else 'F.Cu')
            item.sync_transform()
        self._apply_layer_visibility()
        self._update_info()
        self.board_changed.emit(self.board)
        self.route_status.emit(self.tr('Selected footprint side changed'))
        return True

    def selected_track_width(self):
        widths = {item.track.width_mm for item in self.scene.selectedItems()
                  if isinstance(item, PcbTrackItem)}
        return next(iter(widths)) if len(widths) == 1 else self.track_width_mm

    def set_track_width(self, width_mm: float):
        width_mm = float(width_mm)
        if not math.isfinite(width_mm) or width_mm < self.board.rules.min_track_width_mm:
            self.route_status.emit(self.tr('Track width is below the board rule'))
            return False
        selected = [item for item in self.scene.selectedItems() if isinstance(item, PcbTrackItem)]
        changed = [item for item in selected if item.track.width_mm != width_mm]
        if changed:
            replacements = {id(item.track): replace(item.track, width_mm=width_mm)
                            for item in changed}
            copper = [(replacements[id(obj)], stroke_path(obj.points, width_mm), layers)
                      if id(obj) in replacements else (obj, shape, layers)
                      for obj, shape, layers in self.board.copper_items(include_zones=False)]
            for candidate in replacements.values():
                error = self.board.routing_error(candidate, copper)
                if error:
                    self.route_status.emit(error)
                    return False
            self._push_undo()
            for item in changed:
                item.prepareGeometryChange()
                item.track.width_mm = width_mm
                item.setToolTip(f'{item.track.net} · {item.track.layer} · {width_mm:g} mm')
                pen = item.pen()
                pen.setWidthF(width_mm)
                item.setPen(pen)
            self.update_scene_rect()
            self.refresh_ratsnest()
            self._update_info()
        self.track_width_mm = width_mm
        if changed:
            self.board_changed.emit(self.board)
        if self._route_cursor is not None:
            self._update_route_preview(self._route_cursor)
        return True

    def set_ratsnest_visible(self, visible: bool):
        self.ratsnest_visible = bool(visible)
        self.ratsnest_check.blockSignals(True)
        self.ratsnest_check.setChecked(visible)
        self.ratsnest_check.blockSignals(False)
        self.refresh_ratsnest()

    def toggle_route_layer(self):
        copper = self.board.copper_layers
        index = copper.index(self.active_layer) if self.active_layer in copper else -1
        self.set_active_layer(copper[(index + 1) % len(copper)])
        self.route_status.emit(
            self.tr('Switched to layer {layer}').format(
                layer=self.active_layer))

    def set_route_mode(self, enabled: bool):
        self.cancel_zone()
        self.cancel_via(announce=False)
        enabled = bool(enabled)
        if enabled:
            self.cancel_pair()
            self.set_area_mode(False)
            if self.active_layer not in self.board.copper_layers:
                self.set_active_layer('F.Cu')
            if not self.is_layer_visible(self.active_layer):
                self.set_layer_visible(self.active_layer, True)
        if not enabled:
            self.cancel_route()
        if self.route_mode != enabled:
            self.route_mode = enabled
            self.route_mode_changed.emit(enabled)
        self.view.setMouseTracking(enabled)
        self.view.setDragMode(QGraphicsView.DragMode.NoDrag if enabled
                              else QGraphicsView.DragMode.RubberBandDrag)
        if enabled:
            message = (self.tr('Route: tap a pad or via to start. Choose Select to cancel.')
                       if self.view.touch_mode else self.tr('Route track: click a pad or via to start'))
        else:
            message = self.tr('Track routing cancelled')
        self.route_status.emit(message)
        self._update_info()

    def start_pair(self):
        if self.pair_gap is not None:
            self.cancel_pair()
            return
        minimum = self.board.rules.clearance_mm
        gap, accepted = QInputDialog.getDouble(
            self, self.tr('Differential pair'), self.tr('Copper gap (mm)'),
            max(0.25, minimum), minimum, max(20.0, minimum), 3)
        if accepted:
            self.set_pair_gap(gap)

    def set_pair_gap(self, gap):
        self.cancel_pair()
        self.set_route_mode(False)
        self.set_area_mode(False)
        if self.active_layer not in self.board.copper_layers:
            self.set_active_layer('F.Cu')
        self.set_layer_visible(self.active_layer, True)
        self.view.set_touch_pan(False)
        self.view.setFocus()
        self.pair_gap = gap
        self.view.setMouseTracking(True)
        self.view.setDragMode(QGraphicsView.DragMode.NoDrag)
        self.pair_mode_changed.emit(True)
        self._update_info()
        self.route_status.emit(self.tr('Pair: choose the first source pad.'))

    def _clear_pair_guides(self):
        for guide in self._pair_guides:
            self.scene.removeItem(guide)
        self._pair_guides.clear()

    def backtrack_pair(self):
        if len(self._pair_pads) == 2 and self._pair_waypoints:
            self._pair_waypoints.pop()
        elif self._pair_pads:
            self._pair_pads.pop()
        self._clear_pair_guides()
        self.route_status.emit(self.tr('Pair: repeat the last point or press Esc to cancel.'))

    def cancel_pair(self):
        if self.pair_gap is None:
            return
        self._clear_pair_guides()
        self.pair_gap = None
        self._pair_pads.clear()
        self._pair_waypoints.clear()
        self.view.setMouseTracking(False)
        self.view.setDragMode(QGraphicsView.DragMode.RubberBandDrag)
        self.pair_mode_changed.emit(False)
        self._update_info()

    def _show_pair_guide(self, position):
        self._clear_pair_guides()
        if len(self._pair_pads) < 2:
            return
        hit = self._pad_at(position)
        # Once the first target is chosen, preview actual validated copper.
        if len(self._pair_pads) == 3 and hit and hit[1].net == self._pair_pads[1][0]:
            try:
                tracks = differential_tracks(
                    self.board, self.active_layer, self.track_width_mm, self.pair_gap,
                    self._pair_pads[:2], [self._pair_pads[2], (hit[1].net, hit[2])],
                    self._pair_waypoints)
            except ValueError:
                tracks = []
            paths = [[QPointF(*p) for p in track.points] for track in tracks]
        else:
            center = (self._pair_pads[0][1] + self._pair_pads[1][1]) / 2
            paths = [[center, *self._pair_waypoints, self.snap_position(position)]]
        for points in paths:
            path = QPainterPath(points[0])
            for point in points[1:]:
                path.lineTo(point)
            guide = QGraphicsPathItem(path)
            guide.setPen(QPen(_layer_color(self.active_layer, self), self.track_width_mm,
                              Qt.PenStyle.DashLine))
            guide.setZValue(5)
            guide.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
            self.scene.addItem(guide)
            self._pair_guides.append(guide)

    def _pair_click(self, position):
        hit = self._pad_at(position)
        count = len(self._pair_pads)
        if hit is None:
            if count == 2:
                self._pair_waypoints.append(self.snap_position(position))
                self._show_pair_guide(position)
            return
        _, pad, point = hit
        if pad.net in ('', '?') or not self._pad_supports_active_layer(pad):
            self.route_status.emit(self.tr('Choose a connected pad on the active copper layer.'))
            return
        if count == 1 and pad.net == self._pair_pads[0][0]:
            self.route_status.emit(self.tr('Choose a source pad on a different net.'))
            return
        if count >= 2 and (pad.net != self._pair_pads[count - 2][0]
                           or point == self._pair_pads[count - 2][1]):
            self.route_status.emit(self.tr('Choose a matching destination pad.'))
            return
        if count < 3:
            self._pair_pads.append((pad.net, point))
            self.route_status.emit((
                self.tr('Pair: choose the second source pad.'),
                self.tr('Pair: click waypoints or choose the first destination pad.'),
                self.tr('Pair: choose the second destination pad.'),)[count])
            return
        try:
            tracks = differential_tracks(
                self.board, self.active_layer, self.track_width_mm, self.pair_gap,
                self._pair_pads[:2], [self._pair_pads[2], (pad.net, point)], self._pair_waypoints)
        except ValueError as error:
            self.route_status.emit(str(error))
            return
        lengths = track_lengths(tracks)
        self._push_undo()
        self.board.tracks.extend(tracks)
        self._draw_board(fit=False)
        self.board_changed.emit(self.board)
        self.route_status.emit(self.tr('Pair routed · length difference {skew:.3f} mm').format(
            skew=abs(lengths[0] - lengths[1])))

    def _pad_supports_active_layer(self, pad):
        return any(self.active_layer in self.board.pad_layers(footprint, pad)
                   for footprint in self.board.footprints
                   if any(candidate is pad for candidate in footprint.pads))

    def _pad_at(self, position):
        closest = None
        closest_score = (True, float('inf'))
        extra = min(1.0, self.view.touch_pick_radius())
        for item in self._footprint_items.values():
            if not item.isVisible():
                continue
            for pad in item.footprint.pads:
                if pad.pad_type == 'npth':
                    continue
                if not any(self.is_layer_visible(layer)
                           for layer in self.board.pad_layers(item.footprint, pad)):
                    continue
                pad_position = item.mapToScene(QPointF(pad.x_mm, pad.y_mm))
                distance = math.hypot(
                    position.x() - pad_position.x(),
                    position.y() - pad_position.y())
                hit = item.mapToScene(expanded_path(pad_shape(pad, False), 0.15))
                exact = hit.contains(position)
                score = (not exact, distance)
                if score < closest_score and (
                        exact or (extra and hit.boundingRect().adjusted(
                            -extra, -extra, extra, extra).contains(position)
                            and expanded_path(hit, extra).contains(position))):
                    closest = (item, pad, pad_position)
                    closest_score = score
        return closest

    @staticmethod
    def _route_corners(start, end):
        dx, dy = end.x() - start.x(), end.y() - start.y()
        diagonal = min(abs(dx), abs(dy))
        offset = QPointF(math.copysign(diagonal, dx), math.copysign(diagonal, dy))
        return start + offset, end - offset

    def _routing_width(self, net):
        return max(self.track_width_mm, self.board.rules.width_for(net))

    def _route_leg(self, end):
        start = self._route_points[-1]
        last_error = None
        blocked = []
        self._route_displacement = {}
        for corner in self._route_corners(start, end):
            points = list(self._route_points)
            for point in (corner, end):
                if point != points[-1]:
                    points.append(point)
            track = PcbTrack(self._route_net, self.active_layer, self._routing_width(self._route_net),
                             [(point.x(), point.y()) for point in points])
            last_error = self.board.routing_error(track)
            if last_error is None:
                return points, None
            if last_error.startswith('Copper clearance'):
                blocked.append((points, track))
        if self.shove_enabled.isChecked():
            for candidate_points, track in blocked:
                plan = shove_tracks(self.board, track)
                if plan:
                    self._route_displacement = plan
                    return candidate_points, None
        return points, last_error

    def _displaced_copper(self):
        objects = [*self.board.tracks, *self.board.vias]
        for index, obj in self._route_displacement.items():
            objects[index] = obj
        split = len(self.board.tracks)
        return objects[:split], objects[split:]

    def _clear_route_preview(self):
        for item in self._shove_preview:
            self.scene.removeItem(item)
        self._shove_preview.clear()
        if self._route_preview is not None:
            self.scene.removeItem(self._route_preview)
            self._route_preview = None

    def _update_route_preview(self, position):
        if self._route_net is None or not self._route_points:
            return
        terminal = self._route_terminal_at(position)
        if terminal is not None and terminal[0] == self._route_net:
            cursor = terminal[1]
        else:
            cursor = self.snap_position(position)
        self._route_cursor = cursor
        self._clear_route_preview()
        points, error = self._route_leg(cursor)
        path = QPainterPath(points[0])
        for point in points[1:]:
            path.lineTo(point)
        preview = QGraphicsPathItem(path)
        pen = QPen(QColor('#ff5470') if error else _layer_color(self.active_layer, self), self._routing_width(self._route_net),
                   Qt.PenStyle.DashLine)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        preview.setPen(pen)
        preview.setZValue(4)
        preview.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
        self.scene.addItem(preview)
        self._route_preview = preview
        for moved in self._route_displacement.values():
            if isinstance(moved, PcbTrack) and moved.layer != self.active_layer:
                continue
            shape = stroke_path(moved.points, moved.width_mm) if isinstance(moved, PcbTrack) else via_shape(moved)
            item = QGraphicsPathItem(shape)
            tint = QColor('#76e3c6')
            tint.setAlpha(155)
            item.setBrush(QBrush(tint))
            item.setPen(QPen(Qt.PenStyle.NoPen))
            item.setZValue(4)
            item.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
            self.scene.addItem(item)
            self._shove_preview.append(item)

    def _route_terminal_at(self, position):
        fallback = None
        if (hit := self._pad_at(position)) is not None:
            item, pad, center = hit
            layers = self.board.pad_layers(item.footprint, pad)
            fallback = (pad.net, center, layers)
            if self.active_layer in layers:
                return fallback
        for via in self.board.vias:
            center = QPointF(via.x_mm, via.y_mm)
            if (any(self.is_layer_visible(layer) for layer in via.layers)
                    and math.hypot(position.x() - via.x_mm, position.y() - via.y_mm)
                    <= via.diameter_mm / 2 + 0.15):
                terminal = (via.net, center, via.layers)
                if self.active_layer in via.layers:
                    return terminal
                fallback = fallback or terminal
        for trace in self.board.tracks:
            if trace.layer == self.active_layer and trace.points:
                for endpoint in (trace.points[0], trace.points[-1]):
                    if math.hypot(position.x() - endpoint[0], position.y() - endpoint[1]) <= max(.12, trace.width_mm):
                        return trace.net, QPointF(*endpoint), (trace.layer,)
        return fallback

    def _route_click(self, position):
        terminal = self._route_terminal_at(position)
        if self._route_net is None:
            if terminal is None:
                self.route_status.emit(self.tr('Start a track on a pad or via'))
                return
            net, center, layers = terminal
            if not net or net == '?':
                self.route_status.emit(
                    self.tr('This terminal has no known net to route'))
                return
            if self.active_layer not in layers:
                self.route_status.emit(
                    self.tr('This terminal is not available on {layer}').format(
                        layer=self.active_layer))
                return
            self._route_net = net
            self._route_points = [center]
            self._route_cursor = center
            self._update_route_preview(position)
            self.route_status.emit(
                self.tr('Routing net {net}; click corners or the target pad or via').format(
                    net=net))
            return

        if terminal is not None:
            net, center, layers = terminal
            if net != self._route_net:
                self.route_status.emit(
                    self.tr('Target pad or via belongs to another net'))
                return
            if self.active_layer not in layers:
                self.route_status.emit(
                    self.tr('This terminal is not available on {layer}').format(
                        layer=self.active_layer))
                return
            if center == self._route_points[0]:
                return
            points, error = self._route_leg(center)
            if error:
                self.route_status.emit(error)
                return
            self._route_points = points
            if len(self._route_points) >= 2:
                self._clear_route_preview()
                self._push_undo()
                self.board.tracks, self.board.vias = self._displaced_copper()
                self.board.tracks.append(PcbTrack(
                    net=self._route_net,
                    layer=self.active_layer,
                    width_mm=self._routing_width(self._route_net),
                    points=[(point.x(), point.y())
                            for point in self._route_points],
                ))
                self._draw_board(fit=False)
                self.board_changed.emit(self.board)
                self.cancel_route(announce=False)
                self.route_status.emit(self.tr('Track committed; continuity recalculated'))
            return

        point = self.snap_position(position)
        if point == self._route_points[-1]:
            return
        points, error = self._route_leg(point)
        if error:
            self.route_status.emit(error)
            return
        self._route_points = points
        self._update_route_preview(point)

    def via_tool(self, technology="mechanical"):
        if self._route_net is not None:
            return self.place_via(technology)
        nets = sorted(self.board.pads_by_net().keys() | {
            obj.net for obj in (*self.board.tracks, *self.board.vias) if obj.net not in ('', '?')})
        if not nets:
            self.route_status.emit(self.tr('Define a net before placing a via'))
            return False
        current = nets.index(self.highlight_net) if self.highlight_net in nets else 0
        net, accepted = QInputDialog.getItem(self, self.tr('Place Via'), self.tr('Net'),
                                             nets, current, False)
        if not accepted:
            return False
        endpoints = self._choose_via_span(technology=technology)
        if endpoints is None:
            return False
        self.set_route_mode(False)
        self.set_area_mode(False)
        self.cancel_pair()
        self._pending_connector = None
        self._pending_via = (net, endpoints, technology)
        self.view.set_touch_pan(False)
        self.view.setFocus()
        self.route_status.emit(self.tr('Click to place the via. Esc cancels.'))
        return True

    def place_laser_stack_tool(self):
        if self._route_net is not None:
            return self.place_via("stacked")
        copper = self.board.copper_layers
        if len(copper) < 4:
            self.route_status.emit(self.tr('A stacked microvia needs at least two adjacent transitions into the PCB.'))
            return
        title = self.tr('Place laser stack')
        outer = [copper[0], copper[-1]]
        start, accepted = QInputDialog.getItem(self, title, self.tr('Entry layer'), outer,
                                               int(self.active_layer == outer[1]), False)
        if not accepted:
            return
        options = [layer for layer in copper[1:-1] if abs(copper.index(layer) - copper.index(start)) > 1]
        end, accepted = QInputDialog.getItem(self, title, self.tr('Destination layer'), options, 0, False)
        if not accepted:
            return
        nets = sorted(self.board.pads_by_net().keys() |
                      {obj.net for obj in (*self.board.tracks, *self.board.vias) if obj.net not in ('', '?')})
        if not nets:
            self.route_status.emit(self.tr('Define a net before placing a via'))
            return
        net, accepted = QInputDialog.getItem(self, title, self.tr('Net'), nets, 0, False)
        if not accepted:
            return
        try:
            for stage in self.board.new_laser_stack(0, 0, net, start, end):
                if error := self.board.via_size_error(stage):
                    raise ValueError(error)
        except ValueError as error:
            QMessageBox.warning(self, title, self.tr(str(error)))
            return
        self.set_route_mode(False)
        self.set_area_mode(False)
        self.cancel_pair()
        self.set_active_layer(start)
        self._pending_connector = None
        self._pending_via = (net, (start, end), 'stacked')
        self.view.set_touch_pan(False)
        self.view.setFocus()
        self.route_status.emit(self.tr('Click to place the laser stack. Esc cancels.'))

    def _choose_via_span(self, transition=None, technology="mechanical"):
        copper = self.board.copper_layers
        full = copper[0], copper[-1]
        if len(copper) == 2 and technology == 'mechanical':
            return full
        if transition:
            spans = [full, tuple(sorted(transition, key=copper.index))]
        else:
            spans = [full] + [(a, b) for i, a in enumerate(copper) for b in copper[i + 1:]
                              if (a, b) != full]
        if technology == 'laser':
            spans = [(a, b) for a, b in spans if copper.index(b) - copper.index(a) == 1 and (a, b) != full]
            if not spans:
                self.route_status.emit(self.tr('A laser microvia needs adjacent layers in a multilayer stack.'))
                return None
        spans = list(dict.fromkeys(spans))
        names = []
        for first, last in spans:
            _, kind = via_span(copper, first, last)
            kind = {'through': self.tr('Through'), 'blind': self.tr('Blind'), 'buried': self.tr('Buried')}[kind]
            names.append(f'{first} → {last} · {kind}')
        if len(spans) == 1:
            return spans[0]
        picked, accepted = QInputDialog.getItem(
            self, self.tr('Via span'), self.tr('Copper layers drilled'), names, 0, False)
        return spans[names.index(picked)] if accepted else None

    def cancel_via(self, announce=True):
        if self._pending_via is not None:
            self._pending_via = None
            if announce:
                self.route_status.emit(self.tr('Via placement cancelled'))

    def _place_pending_via(self, position):
        point = self.snap_position(position)
        net, endpoints, technology = self._pending_via
        stages = (self.board.new_laser_stack(point.x(), point.y(), net, *endpoints)
                  if technology == 'stacked' else [self.board.new_via(point.x(), point.y(), net, endpoints, technology)])
        drills = self.board.drill_holes()
        for via in stages:
            if error := self.board.routing_error(via, drills=drills):
                self.route_status.emit(self.tr(str(error)))
                return False
            drills.append((via, via.x_mm, via.y_mm, via.drill_mm))
        self._push_undo()
        self.board.vias.extend(stages)
        self._draw_board(fit=False)
        self.board_changed.emit(self.board)
        self.route_status.emit(self.tr('Via placed on {net}').format(net=via.net))
        return True

    def place_via(self, technology="mechanical"):
        if not self.route_mode or self._route_net is None:
            return False
        points, error = self._route_leg(self._route_cursor or self._route_points[-1])
        if error:
            self.route_status.emit(error)
            return False
        if len(points) < 2:
            self.route_status.emit(
                self.tr('Add a track segment before placing a via'))
            return False
        copper = self.board.copper_layers
        destinations = [layer for layer in copper if layer != self.active_layer]
        if technology == 'laser':
            destinations = [layer for layer in destinations
                            if abs(copper.index(layer) - copper.index(self.active_layer)) == 1]
        if technology == 'stacked':
            destinations = [layer for layer in copper[1:-1]
                            if self.active_layer in (copper[0], copper[-1])
                            and abs(copper.index(layer) - copper.index(self.active_layer)) > 1]
            if not destinations:
                self.route_status.emit(self.tr('Start the stack on an outer layer with at least two inner transitions.'))
                return False
        destination = destinations[0]
        if len(destinations) > 1:
            destination, accepted = QInputDialog.getItem(
                self, self.tr('Change copper layer'), self.tr('Destination layer'),
                destinations, 0, False)
            if not accepted:
                return False
        endpoints = ((self.active_layer, destination) if technology == 'stacked' else
                     self._choose_via_span((self.active_layer, destination), technology))
        if endpoints is None:
            return False
        point = points[-1]
        stages = (self.board.new_laser_stack(point.x(), point.y(), self._route_net, *endpoints)
                  if technology == 'stacked' else
                  [self.board.new_via(point.x(), point.y(), self._route_net, endpoints, technology)])
        tracks, vias = self._displaced_copper()
        proposed_board = replace(self.board, tracks=tracks, vias=vias) if self._route_displacement else self.board
        drills = proposed_board.drill_holes()
        for via in stages:
            if error := proposed_board.routing_error(via, drills=drills):
                self.route_status.emit(self.tr(str(error)))
                return False
            drills.append((via, via.x_mm, via.y_mm, via.drill_mm))
        self._push_undo()
        self.board.tracks, self.board.vias = tracks, vias
        self.board.tracks.append(PcbTrack(
            net=self._route_net,
            layer=self.active_layer,
            width_mm=self._routing_width(self._route_net),
            points=[(route_point.x(), route_point.y())
                    for route_point in points],
        ))
        self.board.vias.extend(stages)
        self._route_points = [point]
        self._clear_route_preview()
        self._draw_board(fit=False)
        self.board_changed.emit(self.board)
        net = self._route_net
        self._route_net = None
        self.set_active_layer(destination)
        self._route_net = net
        if not self.is_layer_visible(self.active_layer):
            self.set_layer_visible(self.active_layer, True)
        self._update_route_preview(point)
        return True

    def _autoroute_path(self, start, end, start_layers, end_layers, net, layers, direct_only, span=None):
        return route_path(self.board, self._routing_width(net), start, end, start_layers,
                          end_layers, net, layers, direct_only, span)

    def _commit_autoroute(self, path, net, group_count, span=None):
        tracks, vias = [], []
        existing = {}
        for via in self.board.vias:
            if via.net == net:
                existing.setdefault((via.x_mm, via.y_mm), []).append(via.layers)
        current_layer = path[0][2]
        points = [path[0][:2]]
        for x, y, layer in path[1:]:
            if layer != current_layer:
                if len(points) >= 2:
                    tracks.append(PcbTrack(net, current_layer, self._routing_width(net), points))
                if not any(current_layer in span and layer in span
                           for span in existing.get((x, y), ())):
                    via = self.board.new_via(x, y, net, span)
                    vias.append(via)
                    existing.setdefault((x, y), []).append(via.layers)
                current_layer, points = layer, [(x, y)]
            elif (x, y) != points[-1]:
                points.append((x, y))
        if len(points) >= 2:
            tracks.append(PcbTrack(net, current_layer, self._routing_width(net), points))
        if any(math.hypot(via.x_mm - prior.x_mm, via.y_mm - prior.y_mm)
               < (via.drill_mm + prior.drill_mm) / 2 + self.board.rules.clearance_between(net, net)
               for index, via in enumerate(vias) for prior in vias[:index]):
            return False
        copper = self.board.copper_items(include_zones=False)
        if any(self.board.routing_error(obj, copper) for obj in (*tracks, *vias)):
            return False
        track_count, via_count = len(self.board.tracks), len(self.board.vias)
        self.board.tracks.extend(tracks)
        self.board.vias.extend(vias)
        if len(self.board._routing_groups(net)) < group_count:
            return True
        del self.board.tracks[track_count:]
        del self.board.vias[via_count:]
        return False

    def autoroute_from_toolbar(self):
        if self.board.unrouted_connections():
            span = self._choose_via_span()
            if span is not None:
                return self.autoroute(span)
            return False
        return self.autoroute()

    def autoroute(self, span=None):
        self.cancel_zone()
        self.cancel_via(announce=False)
        self.cancel_route(announce=False)
        if not self.board.unrouted_connections():
            self.route_status.emit(self.tr('No unrouted connections'))
            return False
        snapshot = self.board.to_dict()
        copper = self.board.copper_layers
        preferred = self.active_layer if self.active_layer in copper else copper[0]
        ordered = (preferred, *(layer for layer in copper if layer != preferred))
        nets = [net for net, pads in self.board.pads_by_net().items() if len(pads) > 1]
        routed = 0
        passes = [((layer,), direct) for layer in ordered for direct in (True, False)]
        passes.append((ordered, False))

        for layers, direct_only in passes:
            for net in nets:
                groups = self.board._routing_groups(net)
                while len(groups) > 1:
                    endpoints = [
                        [(fp.pad_position(pad), self.board.pad_layers(fp, pad)) for fp, pad in group
                         if set(self.board.pad_layers(fp, pad)).intersection(layers)]
                        for group in groups
                    ]
                    candidates = sorted(
                        ((math.dist(start[0], end[0]), start, end)
                         for index, group in enumerate(endpoints)
                         for following in endpoints[index + 1:]
                         for start in group for end in following),
                        key=lambda candidate: candidate[0],
                    )
                    for _, (start, start_layers), (end, end_layers) in candidates:
                        args = (start, end, start_layers, end_layers, net, layers, direct_only)
                        path = self._autoroute_path(*args) if span is None else self._autoroute_path(*args, span)
                        if path and self._commit_autoroute(path, net, len(groups), span):
                            updated = self.board._routing_groups(net)
                            routed += len(groups) - len(updated)
                            groups = updated
                            break
                    else:
                        break
        if not routed:
            self.route_status.emit(self.tr('Autoroute could not route connections'))
            return False
        failed = len(self.board.unrouted_connections())
        self._push_undo(snapshot)
        self._draw_board(fit=False)
        self.board_changed.emit(self.board)
        self.route_status.emit(self.tr('Autoroute: {routed} routed, {failed} failed').format(
            routed=routed, failed=failed))
        return True

    def cancel_route(self, announce=True):
        had_route = bool(self._route_points)
        self._route_displacement = {}
        self._clear_route_preview()
        self._route_net = None
        self._route_points = []
        self._route_cursor = None
        if had_route and announce:
            self.route_status.emit(self.tr('Track routing cancelled'))

    def _draw_board(self, fit=True):
        self._move_refresh_timer.stop()
        self._pending_connector = None
        self.cancel_zone()
        self.cancel_via(announce=False)
        self.cancel_pair()
        self._clear_route_preview()
        self._invalidate_drc()
        self._ratsnest.clear()
        self._footprint_items.clear()
        self._area_item = None
        self._area_preview = None
        self._area_start = None
        self.scene.clear()

        if self.board.outline is not None:
            self._area_item = PcbBoardAreaItem(self.board.outline, self)
            self.scene.addItem(self._area_item)

        for footprint in self.board.footprints:
            item = PcbFootprintItem(footprint, self)
            self._footprint_items[footprint.reference] = item
            self.scene.addItem(item)

        for text in self.board.texts:
            self.scene.addItem(PcbTextItem(text, self))

        for via in self.board.vias:
            self.scene.addItem(PcbViaItem(via, self))

        for track in self.board.tracks:
            if len(track.points) >= 2:
                self.scene.addItem(PcbTrackItem(track, self))

        self.update_scene_rect()
        self._apply_layer_visibility()
        self._sync_layer_controls()
        if fit:
            self.fit_board()
        self._update_info()

    def _queue_move_refresh(self):
        # Rebuilding scene items or moving scrollbars inside itemChange can
        # re-enter the same mouse move before Qt finishes setting positions.
        if not self._move_refresh_timer.isActive():
            self._move_refresh_timer.start(0)

    def _refresh_moved_items(self):
        self.update_scene_rect()
        self.refresh_ratsnest()
        self._update_info()

    def update_scene_rect(self):
        rects = []
        if self.board.outline is not None:
            x, y, width, height = self.board.outline
            rects.append(QRectF(x - 10.0, y - 10.0,
                                width + 20.0, height + 20.0))

        for footprint in self.board.footprints:
            angle = math.radians(footprint.angle % 180)
            half_width = (abs(math.cos(angle)) * footprint.width_mm
                          + abs(math.sin(angle)) * footprint.height_mm) / 2
            half_height = (abs(math.sin(angle)) * footprint.width_mm
                           + abs(math.cos(angle)) * footprint.height_mm) / 2
            rects.append(QRectF(
                footprint.x_mm - half_width - 20.0,
                footprint.y_mm - half_height - 20.0,
                2 * half_width + 40.0,
                2 * half_height + 40.0,
            ))

        for track in self.board.tracks:
            for x, y in track.points:
                rects.append(QRectF(x - 20.0, y - 20.0, 40.0, 40.0))

        for via in self.board.vias:
            rects.append(QRectF(via.x_mm - 20.0, via.y_mm - 20.0,
                                40.0, 40.0))

        for text in self.board.texts:
            rects.append(QRectF(text.x_mm - 20.0, text.y_mm - 20.0,
                                40.0, 40.0))

        scene_rect = rects[0] if rects else QRectF(-50.0, -40.0, 100.0, 80.0)
        for rect in rects[1:]:
            scene_rect = scene_rect.united(rect)
        if scene_rect != self.scene.sceneRect():
            self.scene.setSceneRect(scene_rect)

    def refresh_ratsnest(self):
        self._filled_zones = self.board.zone_islands()
        self.scene.update()
        for line in self._ratsnest:
            self.scene.removeItem(line)
        self._ratsnest.clear()
        self._connections = self.board.unrouted_connections()
        rows = [f'{pad.net}\n{first.reference}.{pad.number} → {last.reference}.{end_pad.number}'
                for (first, pad), (last, end_pad) in self._connections]
        listing = self.connection_list
        if rows != [listing.item(i).text() for i in range(listing.count())]:
            focused = listing.currentRow() >= 0
            listing.blockSignals(True)
            listing.clear()
            listing.addItems(rows)
            listing.blockSignals(False)
            if focused:
                self.set_highlight_net(None)
        listing.setVisible(bool(rows))
        self.connections_complete.setVisible(not rows)
        self.connections_button.setText(self.tr('Unrouted: {count}').format(count=len(rows)))
        if not self.ratsnest_visible:
            return
        pen = QPen(QColor('#8bafa7'), 0, Qt.PenStyle.DashLine)
        pen.setCosmetic(True)
        for (first_footprint, first_pad), (end_footprint, end_pad) in \
                self._connections:
            first_item = self._footprint_items.get(first_footprint.reference)
            end_item = self._footprint_items.get(end_footprint.reference)
            if first_item is None or end_item is None:
                continue
            start = first_item.mapToScene(QPointF(first_pad.x_mm, first_pad.y_mm))
            end = end_item.mapToScene(QPointF(end_pad.x_mm, end_pad.y_mm))
            line = QGraphicsLineItem(QLineF(start, end))
            line.setPen(pen)
            line.setData(0, first_pad.net)
            line.setOpacity(self.net_opacity(first_pad.net))
            line.setZValue(2.8)
            line.setAcceptedMouseButtons(Qt.MouseButton.NoButton)
            self.scene.addItem(line)
            self._ratsnest.append(line)

    def _show_connections(self):
        self.sidebar.setCurrentWidget(self.connections_page)
        if self._connections:
            self.connection_list.setFocus()
            if self.connection_list.currentRow() == -1:
                self.connection_list.setCurrentRow(0)
            else:
                self._focus_connection(self.connection_list.currentRow())

    def _focus_connection(self, row):
        if not 0 <= row < len(self._connections):
            return
        (first, pad), (last, end_pad) = self._connections[row]
        start = QPointF(*first.pad_position(pad))
        end = QPointF(*last.pad_position(end_pad))
        self.scene.clearSelection()
        self.set_highlight_net(pad.net)
        self.view.fitInView(QRectF(start, end).normalized().adjusted(-5, -5, 5, 5),
                            Qt.AspectRatioMode.KeepAspectRatio)
        self.view.centerOn((start + end) / 2)

    def _update_info(self):
        if self.board.outline is None:
            text = self.tr('{count} footprint(s) · PCB area not assigned').format(
                count=len(self.board.footprints))
        else:
            _, _, width, height = self.board.outline
            text = self.tr('{count} footprint(s) · PCB area {width} × {height}').format(
                count=len(self.board.footprints),
                width=self._format_length(width),
                height=self._format_length(height),
            )
        text += self.tr('\nGrid step: {step}').format(
            step=self._format_length(self.scene.grid_step_mm))
        layer = self.tr('Active layer: {layer}').format(layer=self.active_layer)
        self.select_action.setChecked(not (self.route_mode or self.area_mode or self.pair_gap is not None))
        self.layer_status.setText(f'{self.tr("Routing")} · {layer}' if self.route_mode else layer)
        if self.board.warnings:
            text += self.tr(' · Warnings: {count}').format(count=len(self.board.warnings))
        warnings = '\n'.join(self.board.warnings)
        self.info.setToolTip(warnings)
        self.board_warnings.setPlainText(warnings)
        self.board_warnings.setVisible(bool(warnings))
        self.info.setText(text)

    def _format_length(self, value_mm: float) -> str:
        if self.unit == 'in':
            return f'{value_mm / 25.4:.3f} in'
        return f'{value_mm:.2f} mm'

    def set_unit(self, unit: str):
        if unit not in ('mm', 'in'):
            return
        self.unit = unit
        self.scene.set_unit(unit)
        self.unit_combo.blockSignals(True)
        self.unit_combo.setCurrentText(unit)
        self.unit_combo.blockSignals(False)
        self._update_info()

    def set_area_mode(self, enabled: bool):
        if enabled:
            self.cancel_zone()
            self.cancel_via(announce=False)
        if enabled:
            self.cancel_pair()
        if enabled and self.route_mode:
            self.set_route_mode(False)
        self.area_mode = bool(enabled)
        self.outline_button.setChecked(self.area_mode)
        if self.area_mode:
            self.view.set_touch_pan(False)
            self.view.setFocus()
        self.area_mode_changed.emit(self.area_mode)
        self.view.setDragMode(
            QGraphicsView.DragMode.NoDrag if self.area_mode
            else QGraphicsView.DragMode.RubberBandDrag)
        if not self.area_mode:
            self._area_start = None
            if self._area_preview is not None:
                self.scene.removeItem(self._area_preview)
                self._area_preview = None
        self.select_action.setChecked(not (self.route_mode or self.area_mode or self.pair_gap is not None))

    def _start_area(self, point: QPointF):
        point = self.snap_position(point)
        self._area_start = point
        self._area_preview = QGraphicsRectItem(QRectF(point, point))
        pen = QPen(_color('component', '#65d6a0'), 0.6, Qt.PenStyle.DashLine)
        self._area_preview.setPen(pen)
        self._area_preview.setBrush(QBrush(Qt.BrushStyle.NoBrush))
        self._area_preview.setZValue(-1)
        self.scene.addItem(self._area_preview)

    def _update_area_preview(self, point: QPointF):
        if self._area_preview is not None and self._area_start is not None:
            point = self.snap_position(point)
            self._area_preview.setRect(QRectF(self._area_start, point).normalized())

    def _finish_area(self, point: QPointF):
        if self._area_start is None:
            return
        point = self.snap_position(point)
        rect = QRectF(self._area_start, point).normalized()
        if self._area_preview is not None:
            self.scene.removeItem(self._area_preview)
            self._area_preview = None
        self._area_start = None
        if rect.width() < 2.0 or rect.height() < 2.0:
            return
        self.area_mode = False
        self.view.setDragMode(QGraphicsView.DragMode.RubberBandDrag)
        self._push_undo()
        self._set_outline((rect.x(), rect.y(), rect.width(), rect.height()), emit=True)
        self._draw_board()

    def _set_outline(self, outline, emit=False):
        self.board.outline = tuple(float(value) for value in outline)
        self.board.width_mm, self.board.height_mm = self.board.outline[2:]
        self.update_scene_rect()
        self.scene.update()
        self._update_info()
        if emit:
            self.refresh_ratsnest()
            self.board_changed.emit(self.board)

    def _regenerate(self):
        if self.source_scene is None:
            return
        self._push_undo()
        self.cancel_route(announce=False)
        previous = self.board
        outline = self.board.outline
        placements = {
            footprint.reference: (
                footprint.x_mm, footprint.y_mm,
                footprint.angle, footprint.side,
            )
            for footprint in self.board.footprints if footprint.component_type not in (PCB_CONNECTOR, BGA_FOOTPRINT)
        }
        self.board = build_pcb_board(self.source_scene)
        self.board.outline = outline
        self.board.width_mm, self.board.height_mm = previous.width_mm, previous.height_mm
        self.board.tracks = previous.tracks
        self.board.vias = previous.vias
        self.board.texts = previous.texts
        self.board.zones = previous.zones
        self.board.stackup = previous.stackup
        self.board.layers = previous.layers
        self.board.rules = previous.rules
        old_footprints = {fp.reference: fp for fp in previous.footprints}
        for index, footprint in enumerate(self.board.footprints):
            placement = placements.get(footprint.reference)
            if placement is not None:
                (footprint.x_mm, footprint.y_mm,
                 footprint.angle, footprint.side) = placement
                old = old_footprints[footprint.reference]
                if old.footprint_name == footprint.footprint_name:
                    nets = {pad.number: pad.net for pad in footprint.pads}
                    preserved = deepcopy(old)
                    preserved.value = footprint.value
                    for pad in preserved.pads:
                        pad.net = nets.get(pad.number, '?')
                    self.board.footprints[index] = preserved
                elif old.model_3d is not None:
                    aligned = aligned_step_model(old.model_3d, footprint.footprint_name)
                    if aligned is not old.model_3d:
                        footprint.model_3d = aligned
            warning = self.board.footprints[index].package_warning()
            if warning:
                self.board.warnings.append(warning)
        references = {fp.reference for fp in self.board.footprints}
        for connector in previous.footprints:
            if connector.component_type in (PCB_CONNECTOR, BGA_FOOTPRINT):
                if connector.reference in references:
                    connector.reference = self._connector_reference(references)
                references.add(connector.reference)
                self.board.footprints.append(connector)
        self.board.warnings.append(self.tr('Copper retained on regeneration; run DRC after schematic changes.'))
        self.board_changed.emit(self.board)
        self._draw_board()
