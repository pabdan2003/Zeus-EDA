"""GDSII editor backed by the native hierarchy reader."""
from collections import defaultdict
from math import hypot
from pathlib import Path

from PyQt6.QtCore import QTimer, QSizeF, QSize, QPointF, Qt, QEvent, QSaveFile, QIODevice, QRectF
from PyQt6.QtGui import QImage, QPainter, QFont, QShortcut, QUndoStack, QUndoCommand, QColor, QPainterPath, QPainterPathStroker, QPen, QTransform
from PyQt6.QtWidgets import (QToolButton, QToolBar, QGraphicsPathItem, QTabWidget, QSizePolicy, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QButtonGroup, QInputDialog, QSpinBox, QDoubleSpinBox, QFileDialog, QGraphicsScene,
                             QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QMessageBox,
                             QPushButton, QSplitter, QVBoxLayout, QWidget)
from nodalab.engine.native_exchange import inspect_exchange, write_layout
from .mask_tools import MaskTools
from .mask_canvas import MaskCanvas
from .style import COLORS
from .monochrome_icons import line_icon


def geometry(cells, root):
    """Expand SREF and AREF lazily, in database units with Y up."""
    budget = 250_000
    points_left = 2_000_000

    def walk(name, transform, depth):
        nonlocal budget, points_left
        if depth > 64 or name not in cells:
            raise ValueError('Missing cell or hierarchy deeper than 64 levels.')
        for shape in cells[name]['shapes']:
            xy = shape['xy']
            if 'ref' in shape:
                cols, rows = shape['cols'], shape['rows']
                budget -= cols * rows
                if budget < 0:
                    raise ValueError('Too many expanded instances. Open a smaller design.')
                origin = QPointF(*xy[0])
                dx = dy = QPointF()
                if len(xy) == 3:
                    dx = (QPointF(*xy[1]) - origin) / cols
                    dy = (QPointF(*xy[2]) - origin) / rows
                for i in range(cols):
                    for j in range(rows):
                        p = origin + i * dx + j * dy
                        scale = shape['scale']
                        local = QTransform().translate(p.x(), p.y()).rotate(shape['angle'])
                        local.scale(scale, -scale if shape['mirror'] else scale)
                        yield from walk(shape['ref'], local * transform, depth+1)
                continue
            points_left -= len(xy)
            if points_left < 0:
                raise ValueError('Too many expanded coordinates. Open a smaller design.')
            points = [QPointF(*p) for p in xy]
            if 'label' in shape:
                font = QFont()
                font.setPixelSize(150)
                text = QPainterPath()
                text.addText(points[0].x(),-points[0].y(),font,shape['label'][:64])
                yield tuple(shape['layer']), transform.map(QTransform.fromScale(1,-1).map(text))
                continue
            if shape.get('cap') == 4:
                for end, near, ext in [(0, 1, shape['extensions'][0]), (-1, -2, shape['extensions'][1])]:
                    delta = points[end] - points[near]
                    length = hypot(delta.x(), delta.y())
                    if length:
                        points[end] += delta * (ext / length)
            path = QPainterPath(points[0])
            for point in points[1:]:
                path.lineTo(point)
            if 'width' in shape:
                stroke = QPainterPathStroker()
                stroke.setWidth(max(1, shape['width']))
                stroke.setJoinStyle(Qt.PenJoinStyle.MiterJoin)
                stroke.setCapStyle({1: Qt.PenCapStyle.RoundCap, 2: Qt.PenCapStyle.SquareCap}
                                   .get(shape['cap'], Qt.PenCapStyle.FlatCap))
                path = stroke.createStroke(path)
            else:
                path.closeSubpath()
            if not 1e-12 < hypot(transform.m11(), transform.m12()) < 1e12:
                raise ValueError('Unsupported cumulative magnification.')
            yield tuple(shape['layer']), transform.map(path)

    yield from walk(root, QTransform(), 0)


class MaskLayer(QGraphicsPathItem):
    """Avoid stroking the full mask for scene bounds or cursor hit testing."""
    def __init__(self, canvas, path, pen, fill):
        super().__init__(path)
        self.canvas = canvas
        self.bounds = path.controlPointRect().adjusted(-1, -1, 1, 1)
        self.setPen(pen)
        self.setBrush(fill)
        self.setAcceptedMouseButtons(Qt.MouseButton.NoButton)

    def boundingRect(self):
        return self.bounds

    def paint(self, painter, option, widget=None):
        if not self.canvas.moving.isActive():
            super().paint(painter, option, widget)


class Canvas(MaskCanvas):
    def __init__(self, parent):
        super().__init__(parent)
        self.overview = None
        self.large = False
        self.moving = QTimer(self, singleShot=True, interval=130)
        self.moving.timeout.connect(self.viewport().update)
        self.setScene(QGraphicsScene(self))
        self.setBackgroundBrush(QColor(COLORS['bg']))
        self.setDragMode(self.DragMode.ScrollHandDrag)
        self.setMouseTracking(True)
        self.setTransformationAnchor(self.ViewportAnchor.NoAnchor)


    def prepare_overview(self):
        if not self.large:
            return
        if self.overview is None:
            # Cache only visible mask geometry. Never bake the grid, DRC or selection into it.
            bounds = self.scene().itemsBoundingRect()
            factor = 2048 / max(bounds.width(), bounds.height(), 1)
            image = QImage(2048, max(1, int(bounds.height()*factor)+1),
                           QImage.Format.Format_ARGB32_Premultiplied)
            image.fill(Qt.GlobalColor.transparent)
            painter = QPainter(image)
            painter.scale(factor, factor)
            painter.translate(-bounds.left(), -bounds.top())
            painter.scale(1, -1)
            for layer in sorted(self.editor.paths.values(), key=lambda item: item.zValue()):
                if layer.isVisible():
                    painter.setPen(layer.pen())
                    painter.setBrush(layer.brush())
                    painter.drawPath(layer.path())
            painter.end()
            self.overview = image, QRectF(bounds.topLeft(), QSizeF(image.size())/factor)

    def navigate(self):
        if not self.large:
            return
        self.prepare_overview()
        if not self.moving.isActive():
            self.viewport().update()
        self.moving.start()

    def drawBackground(self, painter, rect):
        super().drawBackground(painter, rect)
        if self.moving.isActive() and self.overview:
            image, target = self.overview
            painter.drawImage(target, image)

    def pan_by(self, x, y):
        if x or y:
            self.navigate()
            for bar, delta in ((self.horizontalScrollBar(), x), (self.verticalScrollBar(), y)):
                bar.setValue(bar.value() - round(delta))

    def fit(self):
        bounds = self.scene().itemsBoundingRect()
        if bounds.isEmpty():
            self.resetTransform()
            self.setSceneRect(-1e7, -1e7, 2e7, 2e7)
            self.scale(.01, .01)
            self.centerOn(0,0)
        else:
            self.setSceneRect(bounds.adjusted(-1e7, -1e7, 1e7, 1e7))
            self.fitInView(bounds, Qt.AspectRatioMode.KeepAspectRatio)
            self.scale(.93, .93)
            self.centerOn(bounds.center())

    def zoom(self, point, factor):
        if .0000001 < self.transform().m11() * factor < 10000:
            self.navigate()
            before = self.mapToScene(point)
            self.scale(factor, factor)
            diff = self.mapToScene(point) - before
            self.translate(diff.x(), diff.y())

    def viewportEvent(self, event):
        if event.type() == QEvent.Type.NativeGesture and event.gestureType() == Qt.NativeGestureType.ZoomNativeGesture:
            self.zoom(event.position().toPoint(), 1 + event.value())
            return True
        if event.type() == QEvent.Type.NativeGesture and event.gestureType() == Qt.NativeGestureType.PanNativeGesture:
            self.pan_by(event.delta().x(), event.delta().y())
            return True
        return super().viewportEvent(event)

    def wheelEvent(self, event):
        pixels = event.pixelDelta()
        angle = event.angleDelta()
        modified = event.modifiers() & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.MetaModifier)
        if not modified and (not pixels.isNull() or event.phase() != Qt.ScrollPhase.NoScrollPhase or angle.x()):
            delta = pixels if not pixels.isNull() else angle / 3
            self.pan_by(delta.x(), delta.y())
        else:
            steps = (angle.y() or pixels.y()) / 120
            self.zoom(event.position().toPoint(), 1.2 ** max(-3, min(3, steps)))
        event.accept()



class Change(QUndoCommand):
    def __init__(self, editor, name, before, after):
        super().__init__()
        self.editor, self.name = editor, name
        self.before, self.after = before, after

    def redo(self):
        self.editor.apply_cell(self.name, self.after)

    def undo(self):
        self.editor.apply_cell(self.name, self.before)


class RouteChange(QUndoCommand):
    def __init__(self, editor, changes):
        super().__init__()
        self.editor = editor
        self.top = editor.current
        self.before = {name: editor.library[name] for name in changes}
        self.after = {name: dict(cell, shapes=cell['shapes'] + changes[name]['shapes'])
                      for name, cell in self.before.items()}
        editor.prepare({**editor.library, **self.after}, self.top)

    def apply(self, cells):
        self.editor.library.update(cells)
        self.editor.apply_cell(self.top, self.editor.library[self.top]['shapes'])

    def undo(self):
        self.apply(self.before)

    def redo(self):
        self.apply(self.after)


class SiliconWorkspace(MaskTools, QWidget):
    def __init__(self, parent):
        super().__init__(parent)
        self.host = parent
        self.history = QUndoStack(self)
        self.history.setUndoLimit(100)
        self.history.cleanChanged.connect(self.title)
        self.hidden = set()
        self.file = None
        self.setWindowTitle(self.tr('Silicon'))
        self.resize(1120, 730)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 4)
        outer.setSpacing(3)
        def toolbar():
            row = QToolBar(self)
            row.setObjectName('mask_bar')
            row.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            row.setIconSize(QSize(16,16))
            outer.addWidget(row)
            return row
        bar = toolbar()
        self.canvas = Canvas(self)
        self.cells = QComboBox()
        self.cells.setMinimumWidth(100)
        self.layers = QListWidget()
        self.info = QLabel()
        self.paths = {}

        def button(layout, name, action):
            b = QPushButton(self.tr(name))
            b.setAutoDefault(False)
            b.clicked.connect(action)
            layout.addWidget(b)

        def icon(row, key, text, callback):
            action = row.addAction(line_icon(key), self.tr(text))
            action.triggered.connect(lambda checked: callback())
            row.widgetForAction(action).setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly)
            return action

        icon(bar, 'new', 'New', self.new)
        icon(bar, 'folder', 'Open GDSII…', self.choose)
        icon(bar, 'save', 'Save', self.save)
        bar.addSeparator()
        undo = icon(bar, 'undo', 'Undo', self.history.undo)
        redo = icon(bar, 'redo', 'Redo', self.history.redo)
        for action, signal in [(undo,self.history.canUndoChanged),(redo,self.history.canRedoChanged)]:
            action.setEnabled(False)
            signal.connect(action.setEnabled)
        bar.addSeparator()
        bar.addWidget(QLabel(self.tr('Cell')))
        self.cells.setMaximumWidth(340)
        self.cells.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.cells.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        bar.addWidget(self.cells)
        icon(bar, 'plus', '+ Cell', self.new_cell)
        spacer = QWidget()
        spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        bar.addWidget(spacer)
        for key, name, factor in [('minus','Zoom out', .8), ('plus','Zoom in', 1.25)]:
            icon(bar, key, name, lambda f=factor: self.canvas.zoom(self.canvas.viewport().rect().center(), f))
        icon(bar, 'fit', 'Fit', self.canvas.fit)
        tools = toolbar()
        self.modes = QButtonGroup(self)
        for mode, text, key in [('select','Select','select'), ('rect','Rectangle','rect'),
                                ('polygon','Polygon','polygon'), ('path','Path','route'),
                                ('route','Autoroute','auto'), ('pin','Pin','pin')]:
            if mode in ('rect','path'):
                tools.addSeparator()
            b = QToolButton()
            b.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
            b.setText(self.tr(text))
            b.setIcon(line_icon(key))
            b.setCheckable(True)
            tools.addWidget(b)
            self.modes.addButton(b)
            b.clicked.connect(lambda _, m=mode: self.canvas.set_mode(m))
            if mode == 'select':
                self.select_btn = b
        tools.addSeparator()
        for text, slot in [('MOS…',self.mos), ('Dimensions…',self.dimensions), ('Instance…',self.instance)]:
            tools.addAction(self.tr(text)).triggered.connect(lambda _, fn=slot: fn())
        tools.addSeparator()
        for op, text in [('rotate','Rotate'),('duplicate','Duplicate'),('delete','Delete')]:
            icon(tools, 'reload' if op=='rotate' else op, text, lambda k=op: self.modify(k))
        self.hint = QLabel()
        self.hint.setObjectName("mask_hint")
        outer.addWidget(self.hint)
        for key, slot in [('Ctrl+Z',self.history.undo), ('Ctrl+Shift+Z',self.history.redo),
                          ('Ctrl+Y',self.history.redo),('Ctrl+D',lambda: self.modify('duplicate'))]:
            shortcut = QShortcut(key, self)
            shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            shortcut.activated.connect(slot)
        split = QSplitter()
        outer.addWidget(split, 1)
        split.addWidget(self.canvas)
        panel = QTabWidget()
        panel.setObjectName('mask_inspector')
        def page(title):
            widget = QWidget()
            panel.addTab(widget, self.tr(title))
            layout = QVBoxLayout(widget)
            layout.setContentsMargins(12, 12, 12, 10)
            layout.setSpacing(8)
            return layout
        side = page('Geometry')
        side.addWidget(QLabel(self.tr('MASK GEOMETRY')))
        def number(title, value, decimal=False):
            row = QHBoxLayout()
            row.addWidget(QLabel(self.tr(title)))
            field = QDoubleSpinBox() if decimal else QSpinBox()
            if decimal:
                field.setDecimals(4)
                field.setRange(.0001, 10000)
                field.setSuffix(' µm')
            else:
                field.setRange(0, 32767)
            field.setValue(value)
            row.addWidget(field, 1)
            side.addLayout(row)
            return field
        self.layer = number('Layer', 1)
        self.datatype = number('Datatype', 0)
        self.presets = QComboBox()
        self.presets.addItem(self.tr('Custom layer'))
        self.presets.setMinimumContentsLength(16)
        self.presets.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.load_process_layers()
        side.addWidget(self.presets)
        self.presets.activated.connect(self.preset)
        self.layer.valueChanged.connect(self.sync_preset)
        self.datatype.valueChanged.connect(self.sync_preset)
        self.grid = number('Grid', .05, True)
        self.width_box = number('Width', .2, True)
        apply_row = QHBoxLayout()
        side.addLayout(apply_row)
        button(apply_row, 'Apply to selection', lambda: self.modify('properties'))
        button(apply_row, 'Route nets', self.route_nets)
        self.route_children = QCheckBox(self.tr('Include referenced cells'))
        side.addWidget(self.route_children)
        self.grid.valueChanged.connect(lambda: self.canvas.viewport().update())
        side.addSpacing(6)
        side.addWidget(QLabel(self.tr('LAYERS  /  DATATYPE')))
        side.addWidget(self.layers)
        layer_buttons = QHBoxLayout()
        side.addLayout(layer_buttons)
        button(layer_buttons, 'All', lambda: self.filter_layers(False))
        button(layer_buttons, 'Isolate', lambda: self.filter_layers(True))
        flow = page('Verification')
        flow.addWidget(QLabel(self.tr('DESIGN FLOW')))
        self.setup_flow(flow)
        flow.addStretch()
        split.addWidget(panel)
        split.setStretchFactor(0, 1)
        split.setStretchFactor(1, 0)
        split.setSizes([860, 318])
        footer = QHBoxLayout()
        outer.addLayout(footer)
        footer.addWidget(self.info, 1)
        footer.addWidget(self.canvas.coords)
        self.cells.currentTextChanged.connect(self.select)
        self.layers.itemChanged.connect(self.visibility)
        self.layers.itemClicked.connect(self.pick_layer)
        self.new()

    def load_process_layers(self):
        import xml.etree.ElementTree as ET
        from nodalab.paths import user_directory
        path = user_directory() / 'eda/ihp-open-pdk/ihp-sg13g2/libs.tech/klayout/tech/sg13g2.lyp'
        try:
            data = ET.parse(path)
        except (OSError, ET.ParseError):
            self.presets.hide()
            return
        for item in data.iter():
            name = item.findtext('name', '')
            src = item.findtext('source', '').split('/')
            if name.endswith('.drawing') and len(src) == 2 and all(x.isdigit() for x in src):
                self.presets.addItem(f"SG13G2 · {name[:-8]}  ({'/'.join(src)})", tuple(map(int,src)))

    def preset(self, index):
        choice = self.presets.itemData(index)
        if choice:
            self.layer.setValue(choice[0])
            self.datatype.setValue(choice[1])

    def sync_preset(self):
        for index in range(1,self.presets.count()):
            if self.presets.itemData(index) == tuple(self.current_layer()):
                self.presets.setCurrentIndex(index)
                return
        self.presets.setCurrentIndex(0)

    def pick_layer(self, row):
        layer, datatype = map(int, row.text().split('/'))
        self.layer.setValue(layer)
        self.datatype.setValue(datatype)

    def current_layer(self):
        return [self.layer.value(), self.datatype.value()]

    def track_width(self):
        return max(1, round(self.width_box.value()/self.canvas.units))

    def filter_layers(self, isolate):
        current = max(0, self.layers.currentRow())
        for i in range(self.layers.count()):
            show = not isolate or current == i
            self.layers.item(i).setCheckState(Qt.CheckState.Checked if show else Qt.CheckState.Unchecked)

    def visibility(self, item):
        path = self.paths[item.data(Qt.ItemDataRole.UserRole)]
        visible = item.checkState() == Qt.CheckState.Checked
        self.canvas.moving.stop()
        self.canvas.overview = None
        self.canvas.viewport().update()
        path.setVisible(visible)
        if visible:
            self.hidden.discard(item.text())
        else:
            self.hidden.add(item.text())
            self.canvas.cancel()

    def choose(self, path=None):
        if not path:
            path, _ = QFileDialog.getOpenFileName(self, self.tr('Open layout'), '', 'GDSII (*.gds *.gdsii *.strm)')
        if path and self.confirm_close():
            try:
                self.load(Path(path))
                from .start import recent_files
                recent_files(path)
            except (ValueError, RuntimeError, OSError) as exc:
                QMessageBox.warning(self, 'GDSII', str(exc))

    def load(self, path):
        with path.open('rb') as stream:
            data = stream.read(64*1024*1024 + 1)
            report = inspect_exchange(data, 'layout')
        if not 1e-12 <= report['dbu_m'] <= 1e-3:
            raise ValueError(self.tr('Unsupported database unit.'))
        if report['cyclic'] or report['missing'] or not report['top']:
            raise ValueError(self.tr('Layout contains unresolved or cyclic cell references.'))
        cells = {c['name']: c for c in report['cells']}
        top = report['top'][0]
        paths = self.prepare(cells, top)
        for cell in cells.values():
            for i, shape in enumerate(cell['shapes']):
                shape['original'] = i
        self.original = data
        self.file = path
        self.hidden.clear()
        self.history.clear()
        self.library = cells
        self.canvas.units = report['dbu_m'] * 1e6
        self.cells.blockSignals(True)
        self.cells.clear()
        self.cells.addItems(report['top'] + sorted(set(cells)-set(report['top'])))
        self.cells.blockSignals(False)
        self.title()
        self.select_btn.click()
        self.display(top, paths)

    def select(self, name):
        try:
            paths = self.prepare(self.library, name)
        except ValueError as exc:
            self.cells.blockSignals(True)
            self.cells.setCurrentText(self.current)
            self.cells.blockSignals(False)
            QMessageBox.warning(self, 'GDSII', str(exc))
            return
        self.select_btn.click()
        self.display(name, paths)

    @staticmethod
    def prepare(cells, name):
        layers = defaultdict(QPainterPath)
        for key, path in geometry(cells, name):
            layers[key].addPath(path)
        return layers

    def display(self, name, layers, fit=True):
        self.canvas.cancel()
        self.canvas.moving.stop()
        self.canvas.overview = None
        self.canvas.large = sum(p.elementCount() for p in layers.values()) > 30000
        self.current = name
        scene = self.canvas.scene()
        self.layers.clear()
        self.markers.clear()
        scene.clear()
        self.paths.clear()
        self.canvas.coords.clear()
        for key, path in sorted(layers.items()):
            layer, datatype = key
            color = QColor.fromHsv((layer*137 + datatype*37 + 20) % 360, 150, 242)
            if datatype == 25:
                color = QColor(COLORS['text'])
            path.setFillRule(Qt.FillRule.WindingFill)
            fill = QColor(color)
            fill.setAlpha(255 if datatype == 25 else 49)
            edge = QColor(color)
            edge.setAlpha(145)
            pen = QPen(edge)
            pen.setCosmetic(True)
            node = MaskLayer(self.canvas, path, pen, fill)
            scene.addItem(node)
            if datatype == 25:
                node.setZValue(10)
            node.setTransform(QTransform.fromScale(1, -1))
            label = f'{layer} / {datatype}'
            self.paths[label] = node
            row = QListWidgetItem(label)
            row.setForeground(color)
            row.setData(Qt.ItemDataRole.UserRole, label)
            node.setVisible(label not in self.hidden)
            row.setCheckState(Qt.CheckState.Unchecked if label in self.hidden else Qt.CheckState.Checked)
            self.layers.addItem(row)
        rect = scene.itemsBoundingRect()
        if layers:
            rect = next(iter(layers.values())).boundingRect()
            for path in layers.values():
                rect = rect.united(path.boundingRect())
        unit = self.canvas.units
        self.info.setText(self.tr('Cells {cells} · Layers {layers} · {w:.3f} × {h:.3f} µm').format(
            cells=len(self.library), layers=len(layers), w=rect.width()*unit, h=rect.height()*unit))
        self.canvas.prepare_overview()
        self.schedule_check()
        if fit:
            self.canvas.fit()

    def title(self):
        name = self.tr('Silicon')
        if self.file:
            name += ' · ' + self.file.name
        if not self.history.isClean():
            name += ' *'
        index = self.host.tab_widget.indexOf(self)
        if index >= 0:
            self.host.tab_widget.setTabText(index, name)

    def confirm_close(self):
        if self.history.isClean():
            return True
        choice = QMessageBox.question(self, self.tr('Silicon'), self.tr('Save layout changes?'),
            QMessageBox.StandardButton.Save | QMessageBox.StandardButton.Discard |
            QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Save)
        return choice == QMessageBox.StandardButton.Discard or (
            choice == QMessageBox.StandardButton.Save and self.save())

    def new(self):
        if not self.confirm_close():
            return
        self.file = None
        self.original = b''
        self.library = {'TOP': {'shapes': []}}
        self.history.clear()
        self.hidden.clear()
        self.cells.blockSignals(True)
        self.cells.clear()
        self.cells.addItem('TOP')
        self.cells.blockSignals(False)
        self.canvas.units = .001
        self.sync_preset()
        self.display('TOP', {})
        self.select_btn.click()
        self.title()

    def save(self, save_as=False):
        path = self.file
        if not path or save_as:
            text, _ = QFileDialog.getSaveFileName(self, self.tr('Save layout'), str(path or 'layout.gds'),
                                                  'GDSII (*.gds *.gdsii)')
            if not text:
                return False
            path = Path(text)
            if not path.suffix:
                path = path.with_suffix('.gds')
        try:
            data = write_layout(self.original, self.library)
            target = QSaveFile(str(path))
            if not target.open(QIODevice.OpenModeFlag.WriteOnly) or target.write(data) != len(data) or not target.commit():
                raise OSError(target.errorString())
        except (OSError, RuntimeError, ValueError) as exc:
            QMessageBox.warning(self, self.tr('Could not save layout'), str(exc))
            return False
        from .start import recent_files
        self.file = path
        self.history.setClean()
        self.title()
        recent_files(path)
        return True

    def new_cell(self):
        import re
        name, ok = QInputDialog.getText(self, self.tr('New cell'), self.tr('Cell name'))
        if not ok:
            return
        if name in self.library or not re.fullmatch(r'[A-Za-z0-9_$?]{1,32}', name):
            QMessageBox.warning(self, self.tr('New cell'), self.tr('Use a unique name of 1–32 letters, digits or _ $ ?.'))
            return
        self.history.push(Change(self, name, None, []))

    def instance(self):
        def reaches_current(name, seen):
            if name == self.current:
                return True
            if name in seen:
                return False
            seen.add(name)
            return any(reaches_current(s['ref'], seen) for s in self.library[name]['shapes'] if 'ref' in s)
        candidates = [n for n in self.library if not reaches_current(n, set())]
        if not candidates:
            QMessageBox.information(self, self.tr('Instance'), self.tr('Create another cell first. Cyclic references are not allowed.'))
            return
        target, ok = QInputDialog.getItem(self, self.tr('Instance'), self.tr('Cell'), candidates, 0, False)
        if ok:
            self.modes.setExclusive(False)
            for button in self.modes.buttons():
                button.setChecked(False)
            self.modes.setExclusive(True)
            self.canvas.target = target
            self.canvas.set_mode('instance')

    def apply_cell(self, name, shapes):
        self.cells.blockSignals(True)
        if shapes is None:
            del self.library[name]
            self.cells.removeItem(self.cells.findText(name))
            name = self.cells.currentText()
        else:
            if name not in self.library:
                self.cells.addItem(name)
            self.library[name] = {'shapes': shapes}
        self.cells.setCurrentText(name)
        self.cells.blockSignals(False)
        if name != self.current or self.canvas.mode == 'instance':
            self.select_btn.click()
        self.display(name, self.prepare(self.library, name), fit=name != self.current)

    def commit_shapes(self, shapes):
        if any(abs(x) > 2147483647 for s in shapes for pt in s['xy'] for x in pt):
            QMessageBox.warning(self, 'GDSII', self.tr('Coordinates exceed the GDSII range.'))
            return
        before = self.library[self.current]['shapes']
        if before == shapes:
            return
        if any(len(s['xy']) > 8191 for s in shapes):
            QMessageBox.warning(self, 'GDSII', self.tr('Too many vertices for a GDSII record.'))
            return
        if any('ref' in s for s in shapes):
            try:
                self.prepare(dict(self.library, **{self.current: {'shapes': shapes}}), self.current)
            except ValueError as exc:
                QMessageBox.warning(self, 'GDSII', str(exc))
                return
        self.history.push(Change(self, self.current, before, shapes))

    def dimensions(self):
        """Place a mask rectangle by its lower left corner and size, in micrometres."""
        dlg = QDialog(self)
        dlg.setWindowTitle(self.tr('Rectangle dimensions'))
        form = QFormLayout(dlg)
        fields = []
        unit = self.canvas.units
        x, y = self.canvas.cursor_xy
        for label, value, size in [('X', x*unit, False), ('Y', y*unit, False),
                                  ('Width', 10., True), ('Height', 10., True)]:
            field = QDoubleSpinBox()
            field.setDecimals(6)
            field.setRange(unit if size else -2147483647*unit, 2147483647*unit)
            field.setSingleStep(self.canvas.pitch*unit)
            field.setSuffix(' µm')
            field.setValue(value)
            fields.append(field)
            form.addRow(self.tr(label), field)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dlg.accept)
        buttons.rejected.connect(dlg.reject)
        form.addRow(buttons)
        if dlg.exec():
            x,y,w,h = [round(field.value()/unit) for field in fields]
            self.add(dict(layer=self.current_layer(), xy=[[x,y],[x+w,y],[x+w,y+h],[x,y+h],[x,y]]))
            self.canvas.fit()

    def add(self, shape):
        if 'layer' in shape:
            self.hidden.discard('%s / %s' % tuple(shape['layer']))
        self.commit_shapes(self.library[self.current]['shapes'] + [shape])

    def hit(self, pos):
        # Only edit shapes owned by this cell. Child geometry belongs to its own cell.
        shapes = self.library[self.current]['shapes']
        for i in range(len(shapes)-1, -1, -1):
            shape = shapes[i]
            if 'ref' in shape or '%s / %s' % tuple(shape['layer']) in self.hidden:
                continue
            path = next(geometry({'local': {'shapes': [shape]}}, 'local'))[1]
            if path.contains(pos):
                return i, path
        for i, shape in enumerate(shapes):
            if 'ref' in shape:
                sub = dict(self.library)
                sub[None] = {'shapes': [shape]}
                bounds = QRectF()
                for key, path in geometry(sub, None):
                    if '%s / %s' % key not in self.hidden:
                        bounds = bounds.united(path.boundingRect())
                if bounds.contains(pos):
                    highlight = QPainterPath()
                    highlight.addRect(bounds)
                    return i, highlight
        return None, QPainterPath()

    def modify(self, operation, dx=0, dy=0):
        i = self.canvas.selected
        if i is None:
            self.hint.setText(self.tr('Select a shape first.'))
            return
        shapes = self.library[self.current]['shapes'].copy()
        shape = dict(shapes[i])
        if operation == 'delete':
            shapes.pop(i)
        else:
            if operation in ('rotate', 'duplicate') and 'ref' in shape:
                self.hint.setText(self.tr('Use Instance to place another cell.'))
                return
            if operation == 'duplicate':
                dx = dy = self.canvas.pitch
                shape.pop('original', None)
                i = len(shapes)
                shapes.append(shape)
            if operation == 'rotate':
                a, b = shape['xy'][0]
                shape['xy'] = [(a-y+b, b+x-a) for x,y in shape['xy']]
            elif operation == 'properties':
                if 'ref' in shape:
                    return
                shape['layer'] = self.current_layer()
                if 'width' in shape:
                    shape['width'] = self.track_width()
                self.hidden.discard('%s / %s' % tuple(shape['layer']))
            else:
                shape['xy'] = [(x+dx, y+dy) for x,y in shape['xy']]
            shapes[i] = shape
        self.commit_shapes(shapes)
