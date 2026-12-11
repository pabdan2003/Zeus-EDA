"""File inspection for digital traces and layout exchange formats."""
from PyQt6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFileDialog, QLabel, QMessageBox,
    QPlainTextEdit, QVBoxLayout,
)

from nodalab.engine.native_exchange import inspect_exchange


class ExchangeDialog(QDialog):
    def __init__(self, result, kind, parent):
        super().__init__(parent)
        self.setWindowTitle(self.tr('VCD trace') if kind == 'vcd' else self.tr('GDSII hierarchy'))
        self.resize(680, 490)
        layout = QVBoxLayout(self)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        self.answer = QPlainTextEdit()
        self.answer.setReadOnly(True)
        if kind == 'vcd':
            self.selector = QComboBox()
            for signal in result['signals']:
                self.selector.addItem(' / '.join(signal['names']), signal)
            self.selector.currentIndexChanged.connect(lambda: self._show_signal(result))
            layout.addWidget(self.selector)
            self._show_signal(result)
        else:
            self._show_layout(result)
        layout.addWidget(self.answer)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _show_signal(self, result):
        signal = self.selector.currentData()
        changes = signal['transitions']
        self.summary.setText(self.tr('{bits} bits · {count} transitions · {unit:g} s/tick').format(
            bits=signal['width'], count=len(changes), unit=result['seconds_per_tick']))
        preview = ['t (s)\t' + self.tr('Value')]
        preview.extend(f"{tick * result['seconds_per_tick']:.12g}\t{value}"
                       for tick, value in changes[:10000])
        if len(changes) > 10000:
            preview.append(self.tr('Showing the first 10,000 transitions.'))
        self.answer.setPlainText('\n'.join(preview))

    def _show_layout(self, result):
        self.summary.setText(self.tr('{library} · {count} cells · {unit:g} m/DBU').format(
            library=result['library'], count=len(result['cells']), unit=result['dbu_m']))
        lines = [self.tr('Top cells'), *result['top'], '']
        if result['missing']:
            lines.extend([self.tr('Missing references'), *result['missing'], ''])
        if result['cyclic']:
            lines.extend([self.tr('The hierarchy contains a reference cycle.'), ''])
        for cell in result['cells']:
            lines.append(cell['name'])
            for layer, datatype, count in cell['layers']:
                lines.append(self.tr('  Layer {layer}/{datatype} · {count} elements').format(
                    layer=layer, datatype=datatype, count=count))
            for reference, count in cell['references'].items():
                lines.append(f'  {reference} × {count}')
        self.answer.setPlainText('\n'.join(lines))


def open_exchange_dialog(parent, kind):
    title = parent.tr('Open VCD trace…') if kind == 'vcd' else parent.tr('Inspect GDSII hierarchy…')
    extension = 'VCD (*.vcd)' if kind == 'vcd' else 'GDSII (*.gds *.gds2 *.gdsii)'
    path, _ = QFileDialog.getOpenFileName(parent, title, '', extension)
    if not path:
        return
    try:
        with open(path, 'rb') as file:
            result = inspect_exchange(file.read(64 * 1024 * 1024 + 1), kind)
    except (OSError, ValueError, RuntimeError) as error:
        QMessageBox.warning(parent, title, str(error))
        return
    ExchangeDialog(result, kind, parent).exec()
