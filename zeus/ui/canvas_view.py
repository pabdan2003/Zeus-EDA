"""Shared touch navigation for the schematic and PCB canvases."""
from math import hypot
from time import monotonic

from PyQt6.QtCore import QEvent, QPointF, Qt
from PyQt6.QtGui import QEventPoint, QInputDevice, QMouseEvent
from PyQt6.QtWidgets import QApplication, QGraphicsView


class CanvasView(QGraphicsView):
    _MIN_ZOOM = 0.2
    _MAX_ZOOM = 5.0

    def __init__(self, scene):
        super().__init__(scene)
        self.viewport().setAttribute(Qt.WidgetAttribute.WA_AcceptTouchEvents)
        self.touch_mode = False
        self._sending_touch_mouse = False
        self.touch_pan = False
        self._pan_anchor = None
        self._last_tap = None
        self._reset_contacts()

    def _reset_contacts(self):
        self._contact = None
        self._contact_start = self._contact_last = None
        self._dragging = self._multiple = False
        self._pinch = None

    def zoom_center(self, factor):
        self._zoom_at(factor, QPointF(self.viewport().rect().center()))

    def _zoom_at(self, factor, position):
        current = self.transform().m11()
        factor = max(self._MIN_ZOOM / current, min(factor, self._MAX_ZOOM / current))
        if factor == 1:
            return
        origin = position.toPoint()
        scene_pos = self.mapToScene(origin)
        self.scale(factor, factor)
        self._pan_by(origin - self.mapFromScene(scene_pos))

    def _pan_by(self, delta):
        horizontal, vertical = self.horizontalScrollBar(), self.verticalScrollBar()
        horizontal.setValue(horizontal.value() - round(delta.x()))
        vertical.setValue(vertical.value() - round(delta.y()))

    def _touch_can_drag(self):
        return True

    def _touch_can_double_tap(self):
        return True

    def _cancel_touch_drag(self):
        pass

    def _touch_mouse(self, kind, position):
        left, none = Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton
        button = none if kind == QEvent.Type.MouseMove else left
        buttons = none if kind == QEvent.Type.MouseButtonRelease else left
        event = QMouseEvent(kind, position,
                            QPointF(self.viewport().mapToGlobal(position.toPoint())),
                            button, buttons, Qt.KeyboardModifier.NoModifier)
        previous, self._sending_touch_mouse = self._sending_touch_mouse, True
        try:
            QApplication.sendEvent(self.viewport(), event)
        finally:
            self._sending_touch_mouse = previous

    def touch_pick_radius(self):
        """Extra canvas hit area, measured in logical screen pixels."""
        if self.touch_mode or self._sending_touch_mouse:
            return 12 / self.transform().m11()
        return 0.0

    def _tap(self, position):
        previous, self._last_tap = self._last_tap, None
        now = monotonic()
        kind = QEvent.Type.MouseButtonPress
        if self._touch_can_double_tap() and not self.touch_pan:
            hints = QApplication.styleHints()
            if (previous is not None
                    and now - previous[0] <= hints.mouseDoubleClickInterval() / 1000
                    and (position - previous[1]).manhattanLength() <= hints.startDragDistance()):
                kind = QEvent.Type.MouseButtonDblClick
            else:
                self._last_tap = now, position
        self._touch_mouse(kind, position)
        self._touch_mouse(QEvent.Type.MouseButtonRelease, position)

    def _touch_event(self, event):
        kind = event.type()
        if kind == QEvent.Type.TouchCancel:
            if self._dragging:
                self._cancel_touch_drag()
                self._touch_mouse(QEvent.Type.MouseButtonRelease, self._contact_last)
            self._last_tap = None
            self._reset_contacts()
            return

        points = event.points()
        contacts = {point.id(): self.viewport().mapFromGlobal(point.globalPosition())
                    for point in points
                    if point.state() != QEventPoint.State.Released}
        if kind == QEvent.Type.TouchBegin:
            self._reset_contacts()
            if contacts:
                self._contact, position = next(iter(contacts.items()))
                self._contact_start = self._contact_last = position

        if not self._dragging and (
                self._multiple or len(contacts) >= 2
                or (contacts and self._contact not in contacts)):
            self._multiple = True
            self._last_tap = None
            if len(contacts) == 2:
                ids = tuple(sorted(contacts))
                a, b = (contacts[point_id] for point_id in ids)
                center = (a + b) / 2
                distance = hypot(b.x() - a.x(), b.y() - a.y())
                if self._pinch is not None and ids == self._pinch[0]:
                    _, old_center, old_distance = self._pinch
                    if distance >= 1 and old_distance >= 1:
                        self._zoom_at(distance / old_distance, old_center)
                    self._pan_by(center - old_center)
                self._pinch = ids, center, distance
            else:
                self._pinch = None
            if kind == QEvent.Type.TouchEnd:
                self._reset_contacts()
            return

        if self._contact is None:
            return
        if self._contact not in contacts:
            position = next((self.viewport().mapFromGlobal(point.globalPosition())
                             for point in points
                             if point.id() == self._contact), self._contact_last)
            dragging = self._dragging
            tap = (position - self._contact_start).manhattanLength() < QApplication.startDragDistance()
            self._reset_contacts()
            self._multiple = bool(contacts)  # Ignore fingers still on the canvas.
            if dragging:
                self._touch_mouse(QEvent.Type.MouseButtonRelease, position)
            elif tap:
                self._tap(position)
            else:
                self._last_tap = None
            return

        position = contacts[self._contact]
        self._contact_last = position
        if (not self._dragging and (self.touch_pan or self._touch_can_drag())
                and (position - self._contact_start).manhattanLength() >= QApplication.startDragDistance()):
            self._dragging = True
            self._last_tap = None
            self._touch_mouse(QEvent.Type.MouseButtonPress, self._contact_start)
        if self._dragging:
            self._touch_mouse(QEvent.Type.MouseMove, position)

    def viewportEvent(self, event):
        kind = event.type()
        if (kind in (QEvent.Type.TouchBegin, QEvent.Type.TouchUpdate,
                     QEvent.Type.TouchEnd, QEvent.Type.TouchCancel)
                and event.pointingDevice().type() == QInputDevice.DeviceType.TouchScreen):
            event.accept()
            self._touch_event(event)
            return True
        if self.touch_pan and kind in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick,
                                       QEvent.Type.MouseButtonRelease, QEvent.Type.MouseMove):
            if kind in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick):
                if event.button() == Qt.MouseButton.LeftButton:
                    self._pan_anchor = event.position()
                    event.accept()
                    return True
            elif kind == QEvent.Type.MouseMove and self._pan_anchor is not None:
                self._pan_by(event.position() - self._pan_anchor)
                self._pan_anchor = event.position()
                event.accept()
                return True
            elif kind == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton:
                self._pan_anchor = None
                event.accept()
                return True
        return super().viewportEvent(event)

    def set_touch_pan(self, enabled):
        self.touch_pan = enabled
        self._pan_anchor = None
        if enabled:
            self.viewport().setCursor(Qt.CursorShape.OpenHandCursor)
        else:
            self.viewport().unsetCursor()
