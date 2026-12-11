"""Synchronous four-net SPI capture from simulated voltages."""
import csv
from collections import deque

from PyQt6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog,
    QFormLayout, QHeaderView, QLabel, QSpinBox, QTableWidget, QTableWidgetItem,
    QVBoxLayout,
)

from nodalab.engine.native_serial_bus import decode_full_spi


class SpiCaptureDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle(self.tr('Four-signal SPI capture'))
        self.resize(650, 460)
        self.samples = deque(maxlen=65536)
        self.events = []
        self.selection = None
        layout = QVBoxLayout(self)
        form = QFormLayout()
        self.channels = [QComboBox() for _ in range(4)]
        for name, channel in zip(('SCK', 'MOSI', 'MISO', 'CS'), self.channels):
            channel.setEditable(True)
            form.addRow(name, channel)
        self.threshold = QDoubleSpinBox()
        self.threshold.setRange(-1000, 1000)
        self.threshold.setDecimals(3)
        self.threshold.setValue(1.65)
        self.threshold.setSuffix(' V')
        form.addRow(self.tr('Threshold'), self.threshold)
        self.mode = QComboBox()
        for mode in range(4):
            self.mode.addItem(f'{mode} (CPOL={mode // 2}, CPHA={mode % 2})')
        form.addRow(self.tr('SPI mode'), self.mode)
        self.width = QSpinBox()
        self.width.setRange(4, 32)
        self.width.setValue(8)
        form.addRow(self.tr('Bits per word'), self.width)
        self.lsb = QCheckBox(self.tr('Least significant bit first'))
        self.cs_high = QCheckBox(self.tr('Active-high CS'))
        form.addRow(self.lsb, self.cs_high)
        layout.addLayout(form)
        self.status = QLabel(self.tr('Select four schematic nets. Run the simulation to capture their voltages.'))
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels([self.tr('Time (s)'), self.tr('Frame'), self.tr('Event'),
                                              'MOSI', 'MISO', self.tr('Bits')])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        layout.addWidget(self.table)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        self.acquire = buttons.addButton(self.tr('Start capture'), QDialogButtonBox.ButtonRole.ActionRole)
        self.decode = buttons.addButton(self.tr('Decode'), QDialogButtonBox.ButtonRole.ActionRole)
        self.save = buttons.addButton(self.tr('Export CSV…'), QDialogButtonBox.ButtonRole.ActionRole)
        self.save.setEnabled(False)
        self.decode.setEnabled(False)
        self.acquire.clicked.connect(self._toggle_capture)
        self.decode.clicked.connect(self._decode)
        self.save.clicked.connect(self._export)
        buttons.rejected.connect(self.reject)
        self.finished.connect(self._stop)
        layout.addWidget(buttons)

    def set_available(self, names):
        names = tuple(sorted(names, key=str.casefold))
        if names == getattr(self, '_available', None):
            return
        self._available = names
        for combo in self.channels:
            current = combo.currentText()
            combo.clear()
            combo.addItems(names)
            combo.setCurrentText(current)

    def _toggle_capture(self):
        if self.selection is not None:
            self._stop()
            return
        selected = tuple(combo.currentText().strip() for combo in self.channels)
        if not all(selected) or len(set(selected)) != 4:
            self.status.setText(self.tr('Choose four different nets.'))
            return
        self.selection = selected
        self.samples.clear()
        self.events.clear()
        self.table.setRowCount(0)
        self.save.setEnabled(False)
        self.decode.setEnabled(False)
        self.acquire.setText(self.tr('Stop capture'))
        self.status.setText(self.tr('Waiting for synchronized samples.'))

    def _stop(self):
        self.selection = None
        self.acquire.setText(self.tr('Start capture'))
        self.decode.setEnabled(len(self.samples) >= 2)

    def push(self, times, voltages):
        self.set_available(voltages)
        if self.selection is None or len(times) == 0:
            return
        signals = [voltages.get(net) for net in self.selection]
        if any(signal is None for signal in signals):
            self.status.setText(self.tr('The simulation is missing one or more selected nets.'))
            return
        if self.samples and times[-1] < self.samples[-1][0]:
            self.samples.clear()
        last = self.samples[-1][0] if self.samples else float('-inf')
        self.samples.extend((float(t), float(a), float(b), float(c), float(d))
                            for t, a, b, c, d in zip(times, *signals) if t > last)
        self.status.setText(self.tr('Synchronized samples: {count}').format(count=len(self.samples)))
        self.decode.setEnabled(len(self.samples) >= 2)

    def _decode(self):
        self._stop()
        traces = [[(row[0], row[index]) for row in self.samples] for index in range(1, 5)]
        self.events.clear()
        self.table.setRowCount(0)
        self.save.setEnabled(False)
        try:
            self.events = decode_full_spi(*traces, self.threshold.value(), mode=self.mode.currentIndex(),
                                          width=self.width.value(), lsb_first=self.lsb.isChecked(),
                                          active_high=self.cs_high.isChecked())
        except (ValueError, RuntimeError) as error:
            self.status.setText(self.tr(str(error)))
            return
        labels = {'word': self.tr('Word'), 'select': self.tr('Selected'),
                  'release': self.tr('Released'), 'partial': self.tr('Partial word'),
                  'capture_starts_selected': self.tr('Capture starts with CS active'),
                  'capture_ends_selected': self.tr('Capture ends with CS active')}
        self.table.setRowCount(len(self.events))
        for index, event in enumerate(self.events):
            bits = event['bits']
            label = labels[event['kind']]
            if event['ambiguous']:
                label += ' · ' + self.tr('Coincident edges')
            values = (f"{event['time']:.9g}", str(event['frame']), label,
                      f"0x{event['mosi']:X}" if bits else '—',
                      f"0x{event['miso']:X}" if bits else '—', str(bits))
            for column, value in enumerate(values):
                self.table.setItem(index, column, QTableWidgetItem(value))
        self.save.setEnabled(bool(self.events))

    def _export(self):
        path, _ = QFileDialog.getSaveFileName(self, self.tr('Export CSV…'), 'spi.csv',
                                              self.tr('CSV files (*.csv)'))
        if not path:
            return
        try:
            with open(path, 'w', encoding='utf-8', newline='') as file:
                writer = csv.DictWriter(file, fieldnames=['time', 'frame', 'kind', 'mosi', 'miso', 'bits', 'ambiguous'])
                writer.writeheader()
                writer.writerows(self.events)
        except OSError as error:
            self.status.setText(str(error))
