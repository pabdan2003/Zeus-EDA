"""KPEX cell transient preview."""
import csv

from PyQt6.QtCore import QPointF
from PyQt6.QtGui import QColor, QPainter, QPen, QPolygonF
from PyQt6.QtWidgets import (QSpinBox, QComboBox, QDialog, QDoubleSpinBox, QFileDialog,
    QFormLayout, QHBoxLayout, QLabel, QMessageBox, QPushButton, QVBoxLayout, QWidget)

from nodalab.engine.mask_analysis import read_pex, simulate_pex
from .dialogs.eda_jobs_dialog import EdaWorker


class Plot(QWidget):
    data = None

    def paintEvent(self, event):
        if self.data is None:
            return
        t, vi, vo = self.data
        w, h = self.width()-114, self.height()-60
        low, high = min(min(vi),min(vo)), max(max(vi),max(vo))
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        for n in range(5):
            y = 30 + n*h/4
            p.setPen(self.palette().text().color())
            p.drawText(0,int(y)+4,f'{high-(high-low)*n/4:.3g} V')
            p.setPen(self.palette().mid().color())
            p.drawLine(76,int(y),76+w,int(y))
            p.drawLine(int(76+w*n/4),30,int(76+w*n/4),30+h)
            p.setPen(self.palette().text().color())
            p.drawText(int(62+w*n/4),h+49,f'{t[-1]*1e9*n/4:.4g} ns')
        p.drawText(w-40,16,self.tag)
        for j,(values,color) in enumerate([(vi,'#329ced'),(vo,'#ec8839')]):
            p.setPen(QPen(QColor(color),1.6))
            p.drawText(76+j*180,16,self.names[j])
            p.drawPolyline(QPolygonF([QPointF(76+w*x/t[-1],30+h*(high-y)/max(high-low,1e-12))
                                      for x,y in zip(t,values)]))


class Preview(QDialog):
    def __init__(self, parent, model):
        super().__init__(parent)
        self.model = model
        self.setWindowTitle(self.tr('Post-layout simulation'))
        self.resize(660,570)
        layout = QVBoxLayout(self)
        active = any(card[0].startswith('X') for card in model['devices'])
        note = QLabel(self.tr('SG13G2 LV · PSP103 · Extracted RC · ngspice') if active else self.tr('Extracted RC'))
        note.setWordWrap(True)
        layout.addWidget(note)
        self.form = QWidget()
        layout.addWidget(self.form)
        form = QFormLayout(self.form)
        self.pins = []
        for label, choices in [('Input',['A','IN']),('Output',['Y','B','OUT']),
                               ('Ground',['VSS','GND','SUB!','0']),('Supply',['VDD','VCC'])]:
            field = QComboBox()
            field.addItems(([''] if label=='Supply' else [])+model['ports'])
            for choice in choices:
                if choice in model['ports']:
                    field.setCurrentText(choice)
                    break
            form.addRow(self.tr(label),field)
            self.pins.append(field)
        self.volts = QDoubleSpinBox(minimum=.01,maximum=1.5,value=1.2,suffix=' V')
        self.period = QDoubleSpinBox(decimals=3,minimum=.001,maximum=1000000,value=1,suffix=' ns')
        form.addRow(self.tr('High level'),self.volts)
        form.addRow(self.tr('Square wave period'),self.period)
        self.corner = QComboBox()
        self.corner.addItems(['TT','SS','FF','SF','FS','TT_STAT'])
        self.seed = QSpinBox(minimum=1, maximum=2147483500, value=1)
        self.samples = QSpinBox(minimum=1, maximum=64, value=1)
        self.seed.setEnabled(False)
        self.samples.setEnabled(False)
        self.corner.currentTextChanged.connect(self.set_statistical)
        self.temp = QDoubleSpinBox(minimum=-40,maximum=125,value=27,suffix=' °C')
        if active:
            form.addRow(self.tr('Process corner'),self.corner)
            form.addRow(self.tr('Temperature'),self.temp)
            form.addRow(self.tr('First seed'),self.seed)
            form.addRow(self.tr('Monte Carlo samples'),self.samples)
        self.plot = Plot()
        layout.addWidget(self.plot,1)
        row = QHBoxLayout()
        layout.addLayout(row)
        self.run = QPushButton(self.tr('Simulate'))
        self.save = QPushButton(self.tr('Export CSV…'))
        self.save.setEnabled(False)
        self.run.clicked.connect(self.start)
        self.save.clicked.connect(self.export)
        row.addWidget(self.run)
        row.addWidget(self.save)
        self.worker = None

    def set_statistical(self, corner):
        for field in (self.seed, self.samples):
            field.setEnabled(corner == 'TT_STAT')

    def start(self):
        pins = [p.currentText() for p in self.pins]
        args = (*pins, self.volts.value(), self.period.value()*1e-9, self.corner.currentText().lower(),self.temp.value())
        self.first = self.seed.value()
        count = self.samples.value() if self.corner.currentText() == 'TT_STAT' else 1
        self.form.setEnabled(False)
        self.run.setEnabled(False)
        self.save.setEnabled(False)
        self.plot.names = pins[:2]
        self.plot.tag = f"{self.corner.currentText()}   {self.temp.value():g} °C" if self.corner.isVisible() else ""
        self.plot.data = None
        self.plot.update()
        self.worker = EdaWorker(lambda: [simulate_pex(self.model,*args,seed=self.first+j) for j in range(count)],self)
        self.worker.result.connect(self.completed)
        self.worker.finished.connect(lambda: self.run.setEnabled(True))
        self.worker.start()

    def completed(self, data, error):
        self.form.setEnabled(True)
        if error:
            QMessageBox.warning(self,'KPEX',error)
            return
        self.traces = data
        self.plot.data = data[0]
        if len(data) > 1:
            self.plot.tag = f"1 / {len(data)} · CSV × {len(data)}"
        self.plot.update()
        self.save.setEnabled(True)

    def reject(self):
        if not self.worker or not self.worker.isRunning():
            super().reject()

    def export(self):
        name = QFileDialog.getSaveFileName(self,'CSV','transient.csv','CSV (*.csv)')[0]
        if name:
            try:
                with open(name,'w',newline='') as file:
                    writer = csv.writer(file)
                    if len(self.traces) == 1:
                        writer.writerow(['t_s','input_V','output_V'])
                        writer.writerows(zip(*self.plot.data))
                    else:
                        writer.writerow(['seed','t_s','input_V','output_V'])
                        for j, trace in enumerate(self.traces):
                            writer.writerows((self.first+j,*row) for row in zip(*trace))
            except OSError as exc:
                QMessageBox.warning(self,'CSV',str(exc))


def preview(parent, path):
    try:
        model = read_pex(path)
        if len(model['ports']) not in (3,4):
            raise ValueError(parent.tr('Select a cell with three or four ports.'))
        Preview(parent,model).exec()
    except (ValueError,RuntimeError,OSError) as exc:
        QMessageBox.warning(parent,'KPEX',str(exc))
