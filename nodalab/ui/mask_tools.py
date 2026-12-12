"""SG13G2 tools for the active silicon cell."""
from math import floor, ceil
from PyQt6.QtCore import Qt, QTimer, QObject, QRunnable, QThreadPool, pyqtSignal, QPointF
from PyQt6.QtGui import QColor, QPen
from PyQt6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox,
    QFileDialog, QFormLayout, QHBoxLayout, QLabel, QMessageBox, QPushButton, QSpinBox)

from nodalab.engine.native_eda_jobs import active_project, mask_job
from nodalab.engine.native_exchange import write_layout
from nodalab.engine.mask_analysis import live_drc


class Signals(QObject):
    done = pyqtSignal(int, object, str)


class Check(QRunnable):
    def __init__(self, revision, data, top):
        super().__init__()
        self.signals = Signals()
        self.args = data, top
        self.revision = revision

    def run(self):
        try:
            result = live_drc(*self.args)
        except Exception as exc:
            self.signals.done.emit(self.revision, None, str(exc))
        else:
            self.signals.done.emit(self.revision, result, '')


class MaskTools:
    def setup_flow(self, side):
        row = QHBoxLayout()
        side.addLayout(row)
        self.flow = QComboBox()
        self.flow.setMinimumContentsLength(15)
        self.flow.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        for label, kind in [('RTL testbench…','testbench'), ('Synthesis…','synthesis'),
                            ('Place and route…','physical'), ('DRC / LVS / extraction…','asic'),
                            ('Power and reliability…','power')]:
            self.flow.addItem(self.tr(label), kind)
        row.addWidget(self.flow, 1)
        run = QPushButton(self.tr('Run'))
        row.addWidget(run)
        run.clicked.connect(lambda: self.host._open_eda_job(self.flow.currentData()))
        side.addWidget(QLabel(self.tr('ACTIVE CELL · SG13G2')))
        row = QHBoxLayout()
        side.addLayout(row)
        for stage in ('drc','lvs','pex','all'):
            b = QPushButton(self.tr('All') if stage=='all' else stage.upper())
            b.clicked.connect(lambda _, k=stage: self.verify_cell(k))
            row.addWidget(b)
        b = QPushButton(self.tr('Post-layout simulation…'))
        b.clicked.connect(self.post_layout)
        side.addWidget(b)
        self.live = QCheckBox(self.tr('Live DRC · core rules'))
        side.addWidget(self.live)
        self.findings = QComboBox()
        self.findings.setMinimumContentsLength(15)
        self.findings.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.findings.activated.connect(self.locate_marker)
        side.addWidget(self.findings)
        self.markers = []
        self.revision = 0
        self.checking = False
        self.timer = QTimer(self, singleShot=True, interval=350)
        self.timer.timeout.connect(self.run_check)
        self.live.toggled.connect(self.schedule_check)

    def schedule_check(self):
        self.timer.stop()
        self.revision += 1
        for item in self.markers:
            self.canvas.scene().removeItem(item)
        self.markers.clear()
        self.findings.clear()
        self.findings.setVisible(self.live.isChecked())
        if self.live.isChecked():
            if self.paths:
                self.findings.addItem(self.tr('Checking…'))
                self.timer.start()
            else:
                self.findings.addItem(self.tr('Empty cell'))

    def run_check(self):
        if self.checking:
            return
        try:
            task = Check(self.revision, write_layout(self.original, self.library), self.current)
        except (ValueError, RuntimeError, OSError) as exc:
            self.check_done(self.revision, None, str(exc))
            return
        self.checking = True
        task.signals.done.connect(self.check_done)
        QThreadPool.globalInstance().start(task)

    def check_done(self, revision, result, error):
        self.checking = False
        if revision != self.revision:
            if self.live.isChecked() and self.paths:
                self.timer.start()
            return
        self.findings.clear()
        self.findings.setToolTip(error)
        if error:
            self.findings.addItem(self.tr('DRC failed · see tooltip'))
            return
        count, markers = result
        self.findings.addItem(self.tr('Violations: {n} · Markers: {m}').format(n=count,m=len(markers)))
        pen = QPen(QColor('#ff425e'))
        pen.setCosmetic(True)
        pen.setWidth(2)
        u = self.canvas.units
        for rule, a,b,c,d in markers:
            item = self.canvas.scene().addRect(a/u,-d/u,max(1,(c-a)/u),max(1,(d-b)/u),pen,QColor(255,50,70,60))
            item.setZValue(100)
            item.setToolTip(rule)
            self.markers.append(item)
            self.findings.addItem(f'{rule} · {a:g}, {b:g} µm')

    def locate_marker(self, index):
        if index:
            box = self.markers[index-1].rect()
            pad = max(.5/self.canvas.units, box.width(), box.height())
            self.canvas.fitInView(box.adjusted(-pad,-pad,pad,pad), Qt.AspectRatioMode.KeepAspectRatio)

    def verify_cell(self, stage):
        from .dialogs.eda_jobs_dialog import EdaJobDialog
        schematic = ''
        if stage in ('lvs','all'):
            schematic = QFileDialog.getOpenFileName(self, self.tr('Reference schematic'), '',
                                                     'SPICE (*.cdl *.spice *.sp *.cir)')[0]
            if not schematic:
                return
        folder = QFileDialog.getExistingDirectory(self, self.tr('Results folder'))
        if not folder:
            return
        try:
            project, directory = active_project(folder, write_layout(self.original, self.library),
                                                self.current, stage, schematic)
            EdaJobDialog(self, project, 'asic', directory).exec()
        except (OSError, RuntimeError, ValueError) as exc:
            QMessageBox.warning(self, 'SG13G2', str(exc))

    def post_layout(self):
        from .pex_preview import preview
        path = QFileDialog.getOpenFileName(self, 'KPEX', '', 'SPICE (*.spice *.sp *.cir)')[0]
        if path:
            preview(self, path)

    def mos(self):
        dialog = QDialog(self)
        dialog.setWindowTitle('MOS · SG13G2')
        form = QFormLayout(dialog)
        kind = QComboBox()
        kind.addItems(['NMOS LV','PMOS LV'])
        form.addRow(self.tr('Device'),kind)
        def dimension(label, low, high, value):
            field = QDoubleSpinBox(decimals=3, minimum=low, maximum=high, singleStep=.005, suffix=' µm')
            field.setValue(value)
            form.addRow(label,field)
            return field
        width = dimension(self.tr('Width per finger'),.4,100,1)
        length = dimension(self.tr('Gate length'),.13,10,.13)
        fingers = QSpinBox(minimum=1, maximum=32)
        form.addRow(self.tr('Fingers'),fingers)
        x = dimension('X',-2000000,2000000,0)
        y = dimension('Y',-2000000,2000000,0)
        form.addRow(QLabel(self.tr('Left bulk tie · alternating S/D · gate above')))
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if dialog.exec():
            self.place_mos(bool(kind.currentIndex()), round(width.value()*1000), round(length.value()*1000),
                           fingers.value(), [round(x.value()*1000), round(y.value()*1000)])

    def place_mos(self, pmos, w, l, n, origin):
        from .silicon import Change
        try:
            if abs(self.canvas.units-.001)>1e-10:
                raise ValueError(self.tr('Use a 1 nm database unit.'))
            shapes = mask_job('mos', pmos=pmos,w=w,l=l,n=n,origin=origin)
            for shape in shapes:
                shape['xy'] = [[x-origin[0],y-origin[1]] for x,y in shape['xy']]
            base = f'{"P" if pmos else "N"}_W{w}_L{l}_F{n}'
            name = base
            suffix = 1
            while name in self.library and (name == self.current or self.library[name]['shapes'] != shapes):
                name = f'{base}_{suffix}'
                suffix += 1
            parent = self.current
            first = not self.paths
            self.history.beginMacro(base)
            try:
                if name not in self.library:
                    self.history.push(Change(self,name,None,shapes))
                    self.cells.setCurrentText(parent)
                self.add(dict(ref=name,xy=[origin],cols=1,rows=1,mirror=False,angle=0,scale=1))
            finally:
                self.history.endMacro()
            if first:
                self.canvas.fit()
        except (ValueError, RuntimeError) as exc:
            QMessageBox.warning(self,'MOS',str(exc))

    def autoroute(self, start, end):
        from .silicon import geometry
        try:
            layer, datatype = self.current_layer()
            if datatype or layer not in (8,10,30,50,67) or abs(self.canvas.units-.001)>1e-10:
                raise ValueError(self.tr('Select Metal1–Metal5, datatype 0, with a 1 nm database unit.'))
            obstacles = []
            for key, path in geometry(self.library, self.current):
                if key != (layer,0):
                    continue
                if any(path.contains(QPointF(*point)) for point in (start,end)):
                    continue
                box = path.boundingRect()
                obstacles.append([floor(box.left()),floor(box.top()),ceil(box.right()),ceil(box.bottom())])
            self.add(mask_job('route', layer=layer,width=self.track_width(),start=start,end=end,
                              obstacles=obstacles))
        except (ValueError, RuntimeError) as exc:
            QMessageBox.warning(self,self.tr('Autoroute'),str(exc))

    def place_pin(self, point):
        import re
        from PyQt6.QtWidgets import QInputDialog
        from .silicon import geometry
        layer = self.layer.value()
        if layer not in (8,10,30,50,67) or not any(
                key == (layer,0) and path.contains(QPointF(*point))
                for key,path in geometry(self.library,self.current)):
            self.hint.setText(self.tr('Click inside a conductor on the selected metal layer.'))
            return
        name, ok = QInputDialog.getText(self,self.tr('Pin'),self.tr('Port name'))
        if ok and re.fullmatch(r'[a-zA-Z_][a-zA-Z0-9_!$]{0,31}',name):
            self.add(dict(layer=[layer,25],label=name,xy=[point]))
        elif ok:
            QMessageBox.warning(self,'GDSII',self.tr('Invalid port name.'))

    def width_warning(self, mode, start, end):
        layer, datatype = self.current_layer()
        if datatype:
            return 0
        size = self.track_width()
        if mode == 'rect':
            size = min(abs(x-y) for x,y in zip(start,end))
        result = mask_job('width', layer=layer, width=round(size*self.canvas.units*1000))
        return result['minimum'] if result['violation'] else 0

    def route_nets(self):
        from .net_routing import route_all, route_hierarchy
        from .silicon import RouteChange
        try:
            if abs(self.canvas.units-.001)>1e-10:
                raise ValueError(self.tr('Use a 1 nm database unit.'))
            if self.route_children.isChecked():
                changes = route_hierarchy(self.library, self.current, self.track_width())
            else:
                result = route_all(self.library, self.current, self.track_width())
                changes = {self.current: result} if result else {}
            if not changes:
                self.hint.setText(self.tr('No open nets. Use Pin to give disconnected terminals the same name.'))
                return
            command = RouteChange(self, changes)
            for result in changes.values():
                for shape in result['shapes']:
                    self.hidden.discard('%s / %s' % tuple(shape['layer']))
            self.history.push(command)
            totals = {k: sum(r[k] for r in changes.values()) for k in ('nets', 'vias', 'retries')}
            self.hint.setText(self.tr('Routed nets: {nets} · Vias: {vias} · Check DRC and LVS').format(**totals)
                              + self.tr(' · Retries: {retries}').format(**totals))
            self.live.setChecked(True)
        except (ValueError,RuntimeError,OSError) as exc:
            QMessageBox.warning(self,self.tr('Route nets'),str(exc))
