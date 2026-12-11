"""Touch events through the same Qt viewport used by the desktop app."""
import os
from dataclasses import dataclass

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import pytest
from PyQt6.QtCore import QEvent, QPoint, QPointF, QRectF, Qt
from PyQt6.QtGui import (
    QEventPoint, QInputDevice, QNativeGestureEvent, QPointingDevice, QTouchEvent, QWheelEvent,
)
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

from main import MainWindow
from nodalab.pcb import PcbBoard
from nodalab.ui.pcb_editor import PcbEditorWidget
from nodalab.ui.pcb_preview import PcbPreview

_APP = QApplication.instance() or QApplication([])
_SCREEN = QPointingDevice('Test touchscreen', 47, QInputDevice.DeviceType.TouchScreen,
                          QPointingDevice.PointerType.Finger, QInputDevice.Capability.Position,
                          10, 0)
Point = QEventPoint.State
Touch = QEvent.Type


@dataclass
class _Contact:
    number: int
    status: Point
    position: QPointF

    def id(self):
        return self.number

    def state(self):
        return self.status

    def globalPosition(self):
        return self.position


class _TouchEvent(QTouchEvent):
    def __init__(self, kind, contacts):
        super().__init__(kind, _SCREEN)
        self.contacts = contacts

    def points(self):
        # SIP's public QEventPoint constructor discards the supplied contact ID.
        return self.contacts


def _touch(view, kind, *points):
    contacts = [
        _Contact(number, state, view.viewport().mapToGlobal(QPointF(position)))
        for number, state, position in points
    ]
    event = _TouchEvent(kind, contacts)
    assert QApplication.sendEvent(view.viewport(), event)
    assert event.isAccepted()


def _tap(view, position):
    _touch(view, Touch.TouchBegin, (1, Point.Pressed, position))
    _touch(view, Touch.TouchEnd, (1, Point.Released, position))


@pytest.fixture
def window():
    window = MainWindow()
    window.resize(720, 480)
    window.show()
    _APP.processEvents()
    yield window
    window.close()


def test_touch_pinch_leaves_placement_unmodified(window):
    window._set_place_mode('R')
    view = window.view
    original_count = len(window.scene.components)
    original_zoom = view.transform().m11()
    a, b = QPointF(175, 150), QPointF(275, 150)
    _touch(view, Touch.TouchBegin, (1, Point.Pressed, a))
    assert len(window.scene.components) == original_count
    _touch(view, Touch.TouchUpdate, (1, Point.Stationary, a), (2, Point.Pressed, b))
    center = view.mapToScene(((a + b) / 2).toPoint())
    a, b = a + QPointF(10, 0), b + QPointF(70, 0)
    _touch(view, Touch.TouchUpdate, (1, Point.Updated, a), (2, Point.Updated, b))
    moved_center = view.mapToScene(((a + b) / 2).toPoint())
    assert (moved_center - center).manhattanLength() < 2
    _touch(view, Touch.TouchUpdate, (1, Point.Stationary, a), (2, Point.Released, b))
    _touch(view, Touch.TouchEnd, (1, Point.Released, a))
    assert view.transform().m11() == pytest.approx(original_zoom * 1.6)
    assert len(window.scene.components) == original_count

    _tap(view, QPointF(220, 150))
    assert len(window.scene.components) == original_count + 1


def test_tap_drag_and_mouse_fallback_pan(window, monkeypatch):
    scene, view = window.scene, window.view
    scene.clear()
    scene.components.clear()
    scene.wires.clear()
    item = scene.place_component('R', view.mapToScene(view.viewport().rect().center()))
    point = QPointF(view.mapFromScene(item.pos()))
    opened = []
    monkeypatch.setattr(scene, '_edit_component', opened.append)

    _tap(view, point)
    assert item.isSelected()
    _tap(view, point)
    assert opened == [item]

    original = item.pos()
    _touch(view, Touch.TouchBegin, (1, Point.Pressed, point))
    _touch(view, Touch.TouchUpdate, (1, Point.Updated, point + QPointF(50, 0)))
    _touch(view, Touch.TouchEnd, (1, Point.Released, point + QPointF(50, 0)))
    assert item.pos().x() > original.x()

    window._touch_pan_action.setChecked(True)
    before = view.horizontalScrollBar().value()
    original = item.pos()
    p1, p2 = point.toPoint(), (point + QPointF(50, 0)).toPoint()
    QTest.mousePress(view.viewport(), Qt.MouseButton.LeftButton, pos=p1)
    QTest.mouseMove(view.viewport(), p2)
    QTest.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, pos=p2)
    assert view.horizontalScrollBar().value() < before
    assert item.pos() == original
    window._touch_select.trigger()
    assert not view.touch_pan


def test_touch_cancel_does_not_commit_board_outline():
    editor = PcbEditorWidget(board=PcbBoard(outline=(0, 0, 100, 80)))
    editor.show()
    _APP.processEvents()
    editor.set_area_mode(True)
    view = editor.view
    origin = editor.board.outline
    _touch(view, Touch.TouchBegin, (1, Point.Pressed, QPointF(110, 115)))
    _touch(view, Touch.TouchUpdate, (1, Point.Updated, QPointF(360, 300)))
    assert editor._area_preview is not None
    _touch(view, Touch.TouchCancel)
    assert editor._area_preview is None
    assert editor.board.outline == origin
    editor.close()


def test_touch_toolbar_and_route_on_small_screen(window, monkeypatch):
    class Settings:
        def setValue(self, key, value):
            assert key == 'touchMode'
    monkeypatch.setattr(window, '_touch_settings', Settings())
    window._touch_mode_action.setChecked(True)
    _APP.processEvents()
    assert window._touch_toolbar.isVisible()
    assert not window.right_panel.isVisible()
    assert window._touch_toolbar.widgetForAction(window._touch_select).height() >= 44
    window._touch_inspector.setChecked(True)
    assert window.right_panel.isVisible()
    window._touch_inspector.setChecked(False)

    scene = window.scene
    scene.clear()
    scene.components.clear()
    scene.wires.clear()
    scene.place_component('R', QPointF(), node2='signal')
    scene.place_component('R', QPointF(150, 0), node1='signal')
    window._open_pcb_editor(source_scene=scene)
    _APP.processEvents()
    editor = window._active_pcb_editor()
    view = editor.view
    assert window._touch_route.isVisible() and not window._touch_wire.isVisible()
    window._touch_route.trigger()
    assert editor.route_mode and window._pcb_via_action.isEnabled()

    pairs = editor.board.pads_by_net()['signal']
    positions = [QPointF(view.mapFromScene(QPointF(*fp.pad_position(pad))))
                 for fp, pad in pairs]
    start, end = positions
    _tap(view, start)
    assert editor._route_net == 'signal'
    _tap(view, (start + end) / 2 + QPointF(0, 20))
    window._pcb_via_action.trigger()
    assert len(editor.board.vias) == 1
    assert editor.active_layer == 'B.Cu'
    _tap(view, end)
    assert [track.layer for track in editor.board.tracks] == ['F.Cu', 'B.Cu']
    assert editor.board.unrouted_connections() == []
    window._touch_mode_action.setChecked(False)
    assert not window._touch_toolbar.isVisible()
    assert window.right_panel.isVisible()


def test_cancel_wire_from_touch_select_button(window):
    view = window.view
    window._touch_wire.trigger()
    assert window._touch_wire.isChecked()
    _tap(view, QPointF(180, 180))
    assert window.scene._wire_start is not None
    window._touch_select.trigger()
    assert window.scene._wire_start is None
    assert not window._touch_wire.isChecked()


def test_pcb_3d_uses_trackpad_motion_for_orbit_and_pinch_for_zoom():
    preview = PcbPreview(PcbBoard(outline=(0, 0, 40, 25)))
    point = QPointF(140, 100)
    trackpad = QPointingDevice('Test trackpad', 48, QInputDevice.DeviceType.TouchPad,
                               QPointingDevice.PointerType.Finger,
                               QInputDevice.Capability.Position, 2, 0)
    movement = QWheelEvent(point, point, QPoint(18, 12), QPoint(0, 120),
                           Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                           Qt.ScrollPhase.ScrollUpdate, False, device=trackpad)
    _APP.sendEvent(preview, movement)
    assert (preview.yaw, preview.pitch) == pytest.approx((344.9, 45.6))
    assert preview.zoom == 1.0

    center = QRectF(preview.rect()).center()

    def unscaled_position(anchor):
        position = (anchor - center - preview._zoom_offset) / preview.zoom
        return position.x(), position.y()

    pinch_anchor = unscaled_position(point)
    pinch = QNativeGestureEvent(Qt.NativeGestureType.ZoomNativeGesture, trackpad,
                                2, point, point, point, 0.25, QPointF())
    _APP.sendEvent(preview, pinch)
    assert preview.zoom == pytest.approx(1.25)
    assert unscaled_position(point) == pytest.approx(pinch_anchor)

    twist = QNativeGestureEvent(Qt.NativeGestureType.RotateNativeGesture, trackpad,
                                2, point, point, point, 12, QPointF())
    _APP.sendEvent(preview, twist)
    assert preview.yaw == pytest.approx(356.9)

    wheel_position = point + QPointF(90, -23)
    wheel_anchor = unscaled_position(wheel_position)
    mouse = QWheelEvent(wheel_position, wheel_position, QPoint(), QPoint(0, 120),
                        Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                        Qt.ScrollPhase.NoScrollPhase, False)
    _APP.sendEvent(preview, mouse)
    assert preview.zoom == pytest.approx(1.25 * 1.15)
    assert unscaled_position(wheel_position) == pytest.approx(wheel_anchor)
    assert preview.yaw == pytest.approx(356.9)
    preview.view_side(True)
    assert preview.zoom == 1.0 and preview._zoom_offset.isNull()
