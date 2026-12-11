from PyQt6.QtCore import QIODevice, QSaveFile, Qt
from PyQt6.QtWidgets import (QComboBox, QDialog, QDoubleSpinBox, QFileDialog,
                             QFormLayout, QHeaderView, QLabel, QPushButton, QSpinBox,
                             QProgressDialog, QTableWidget, QTableWidgetItem,
                             QAbstractItemView)

from nodalab.engine import MNASolver
from nodalab.engine.components import CurrentSource, VoltageSource
from nodalab.engine.native_dc import source_sweep


class DCSweepDialog(QDialog):
    def __init__(self, circuit, parent):
        super().__init__(parent)
        self.setWindowTitle(self.tr('DC source sweep'))
        self.resize(520, 470)
        self.circuit = circuit
        self.rows = []
        form = QFormLayout(self)
        self.source = QComboBox()
        for source in circuit:
            if isinstance(source, (VoltageSource, CurrentSource)):
                self.source.addItem(source.name, 'V' if isinstance(source, VoltageSource) else 'A')
        self.node = QComboBox()
        node_map, _, _ = MNASolver()._build_maps(circuit)
        self.node.addItems(sorted(node_map.keys() - {'0'}))
        self.start, self.stop = QDoubleSpinBox(), QDoubleSpinBox()
        for field in (self.start, self.stop):
            field.setDecimals(8)
            field.setRange(-1e6, 1e6)
        self.stop.setValue(5.)
        self.count = QSpinBox()
        self.count.setRange(2, 10_001)
        self.count.setValue(101)
        form.addRow(self.tr('Independent source'), self.source)
        form.addRow(self.tr('Observed node'), self.node)
        form.addRow(self.tr('Start'), self.start)
        form.addRow(self.tr('Stop'), self.stop)
        form.addRow(self.tr('Samples'), self.count)
        self.run_button = QPushButton(self.tr('Run sweep'))
        self.run_button.setEnabled(bool(self.source.count() and self.node.count()))
        self.run_button.clicked.connect(self.run_sweep)
        form.addRow(self.run_button)
        self.status = QLabel()
        self.status.setWordWrap(True)
        form.addRow(self.status)
        self.table = QTableWidget(0, 2)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        form.addRow(self.table)
        self.export = QPushButton(self.tr('Export CSV…'))
        self.export.setEnabled(False)
        self.export.clicked.connect(self.save_csv)
        form.addRow(self.export)
        self.source.currentIndexChanged.connect(self.update_units)
        self.update_units()

    def update_units(self):
        unit = self.source.currentData()
        for field in (self.start, self.stop):
            field.setSuffix(f' {unit}' if unit else '')

    def run_sweep(self):
        self.run_button.setEnabled(False)
        self.export.setEnabled(False)
        self.rows = []
        self.table.setRowCount(0)
        self.status.clear()
        count = self.count.value()
        source, node = self.source.currentText(), self.node.currentText()
        self.unit = self.source.currentData()
        progress = QProgressDialog(self.tr('Solving DC operating points…'), self.tr('Cancel'), 0, count, self)
        progress.setWindowModality(Qt.WindowModality.WindowModal)
        progress.setMinimumDuration(350)
        progress.setAutoClose(False)
        progress.setAutoReset(False)
        index = 0

        def cancelled():
            nonlocal index
            progress.setValue(index)
            index += 1
            return progress.wasCanceled()

        try:
            rows, stopped = source_sweep(MNASolver(), self.circuit, source, self.start.value(),
                                         self.stop.value(), count, node, cancelled)
        except (KeyError, ValueError) as error:
            self.status.setText(self.tr('Sweep failed: {error}').format(error=error))
            return
        finally:
            progress.close()
            self.run_button.setEnabled(True)
        self.rows = rows
        self.table.setHorizontalHeaderLabels([f'{source} ({self.unit})', f'V({node}) (V)'])
        self.table.setRowCount(len(rows))
        for row, pair in enumerate(rows):
            for col, value in enumerate(pair):
                self.table.setItem(row, col, QTableWidgetItem(f'{value:.10g}'))
        self.status.setText(self.tr('Sweep cancelled.' if stopped else 'Sweep complete.'))
        self.export.setEnabled(bool(rows))

    def save_csv(self):
        path, _ = QFileDialog.getSaveFileName(self, self.tr('Export CSV…'), 'dc-sweep.csv', '*.csv')
        if not path:
            return
        data = ('source_' + self.unit + ',node_V\n'
                + ''.join(f'{x:.16g},{y:.16g}\n' for x, y in self.rows)).encode()
        output = QSaveFile(path)
        if not output.open(QIODevice.OpenModeFlag.WriteOnly) or output.write(data) != len(data) or not output.commit():
            self.status.setText(output.errorString())
