"""Optional UI panel for the neutral AVR profiles."""
from pathlib import Path

from .runner import find_helper


class AvrComponentController:
    def __init__(self, component, context):
        from PyQt6.QtWidgets import (QComboBox, QHBoxLayout, QLabel,
                                     QPushButton, QVBoxLayout, QWidget)
        self.component = component
        self.ctx = context
        self.tr = context.get('tr', lambda text: text)
        self.runtime = context.get('runtime')
        self.runner = context.get('firmware_runner')
        self.widget = QWidget(context.get('parent'))
        layout = QVBoxLayout(self.widget)
        layout.setContentsMargins(0, 4, 0, 4)
        layout.addWidget(QLabel(self.tr('AVR virtual GPIO')))
        self.pins = QComboBox()
        for pin in component._external_board_pins():
            if isinstance(pin.get('gpio'), int) and pin.get('port') and self.pins.findData(pin['gpio']) < 0:
                self.pins.addItem(pin['name'], pin['gpio'])
        layout.addWidget(self.pins)
        row = QHBoxLayout()
        for value, label in [(0, 'Set LOW'), (1, 'Set HIGH'), (None, 'Release')]:
            button = QPushButton(self.tr(label))
            button.clicked.connect(lambda checked=False, v=value: self.set_gpio(v))
            row.addWidget(button)
        layout.addLayout(row)
        button = QPushButton(self.tr('Load firmware…'))
        button.clicked.connect(self.load_firmware)
        layout.addWidget(button)
        if callable(context.get('step_firmware')):
            row = QHBoxLayout()
            step = QPushButton(self.tr('Step instruction'))
            step.clicked.connect(self._step_instruction)
            row.addWidget(step)
            stop = QPushButton(self.tr('Stop stepping'))
            stop.clicked.connect(self._stop_stepping)
            row.addWidget(stop)
            layout.addLayout(row)
        self.status = QLabel()
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self._update_status()

    def _step_instruction(self):
        try:
            message = self.ctx['step_firmware']()
        except (RuntimeError, ValueError, OSError) as error:
            message = str(error)
        self.status.setText(message)

    def _stop_stepping(self):
        stop = self.ctx.get('stop_firmware_step')
        if callable(stop):
            stop()
        self._update_status()

    def _update_status(self):
        filename = getattr(self.component, 'external_firmware_path', '')
        text = Path(filename).name if filename else self.tr('No Intel HEX loaded')
        helper = (self.tr('Press SIMULATE to run') if find_helper()
                  else self.tr('Optional simavr helper not installed'))
        self.status.setText(f'{text} · {helper}')

    def load_firmware(self):
        choose = self.ctx.get('open_file')
        load = self.ctx.get('load_firmware')
        if not callable(choose) or not callable(load):
            return
        path = choose(self.tr('Load AVR firmware'), self.tr('Intel HEX (*.hex *.ihex)'))
        if not path:
            return
        image = load(path)
        if image is None:
            warn = self.ctx.get('warning')
            if callable(warn):
                warn(self.tr('Invalid firmware'), self.tr('The selected Intel HEX could not be validated.'))
            return
        self._stop_stepping()
        self.component.external_firmware_image = image
        self.component.external_firmware_path = image.path
        self.component.external_firmware_error = ''
        self._update_status()

    def set_gpio(self, value):
        gpio = self.pins.currentData()
        if self.runtime is None or gpio is None or getattr(self.runner, 'running', False):
            return
        self.runtime.pin_mode(gpio, 'INPUT' if value is None else 'OUTPUT')
        if value is not None:
            self.runtime.set_gpio(gpio, value)

    def property_rows(self, _netlist=None):
        definition = self.component.external_definition or {}
        return [(self.tr('Board'), definition.get('name', 'AVR')),
                (self.tr('Pins'), str(definition.get('pin_count', 0))),
                (self.tr('Status'), self.tr('Schematic simulation only; no PCB footprint.'))]
