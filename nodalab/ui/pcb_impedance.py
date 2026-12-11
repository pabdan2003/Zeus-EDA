from PyQt6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox,
                             QFormLayout, QLabel, QPushButton)

from nodalab.pcb_high_speed import impedance


class PcbImpedanceDialog(QDialog):
    def __init__(self, board, active_layer, track_width, parent=None):
        super().__init__(parent)
        self.setWindowTitle(self.tr('Trace impedance'))
        self.board = board
        self.copper = board.copper_layers
        form = QFormLayout(self)
        self.layer = QComboBox()
        self.layer.addItems(self.copper)
        self.layer.setCurrentText(active_layer)
        self.plane_a = QComboBox()
        self.plane_b = QComboBox()
        self.width = QDoubleSpinBox()
        self.width.setDecimals(4)
        self.width.setRange(.001, 100)
        self.width.setValue(track_width)
        self.width.setSuffix(' mm')
        self.spacing = QDoubleSpinBox()
        self.spacing.setDecimals(4)
        self.spacing.setRange(0, 100)
        self.spacing.setSpecialValueText(self.tr('Single-ended'))
        self.spacing.setSuffix(' mm')
        form.addRow(self.tr('Trace layer'), self.layer)
        form.addRow(self.tr('Reference plane'), self.plane_a)
        form.addRow(self.tr('Second reference plane'), self.plane_b)
        form.addRow(self.tr('Track width'), self.width)
        form.addRow(self.tr('Edge-to-edge spacing'), self.spacing)
        calculate = QPushButton(self.tr('Calculate'))
        form.addRow(calculate)
        self.result = QLabel()
        self.result.setWordWrap(True)
        self.result.setMinimumWidth(290)
        form.addRow(self.result)
        self.note = QLabel(self.tr('AN-905 estimate with continuous reference planes and no solder mask.'))
        self.note.setWordWrap(True)
        form.addRow(self.note)
        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close.rejected.connect(self.reject)
        form.addRow(close)
        self.layer.currentTextChanged.connect(self.update_planes)
        for field in (self.plane_a, self.plane_b):
            field.currentIndexChanged.connect(self.result.clear)
        for field in (self.width, self.spacing):
            field.valueChanged.connect(self.result.clear)
        calculate.clicked.connect(self.calculate)
        self.update_planes(self.layer.currentText())

    def update_planes(self, layer):
        index = self.copper.index(layer)
        outer = index in (0, len(self.copper) - 1)
        self.plane_a.clear()
        self.plane_b.clear()
        self.plane_b.setEnabled(not outer)
        if outer:
            self.plane_a.addItems([name for name in self.copper if name != layer])
            self.plane_a.setCurrentIndex(0 if index == 0 else self.plane_a.count() - 1)
        else:
            self.plane_a.addItems(reversed(self.copper[:index]))
            self.plane_b.addItems(self.copper[index + 1:])

    def calculate(self):
        planes = [self.plane_a.currentText()]
        if self.plane_b.isEnabled():
            planes.append(self.plane_b.currentText())
        try:
            result = impedance(self.board, self.layer.currentText(), planes,
                               self.width.value(), self.spacing.value() or None)
        except ValueError as error:
            self.result.setText(self.tr(str(error)))
            return
        lines = [self.tr('Single-ended: {value:.2f} Ω').format(value=result['single_ohms'])]
        if result['differential_ohms'] is not None:
            lines.append(self.tr('Differential: {value:.2f} Ω').format(value=result['differential_ohms']))
        lines.append(self.tr('Height: {h:.4f} mm · εr: {er:g}').format(
            h=result['height_mm'], er=result['relative_permittivity']))
        if result['spacing_outside_range'] or result['impedance_outside_range']:
            lines.append(self.tr('Outside the documented range of the estimate.'))
        self.result.setText('\n'.join(lines))
