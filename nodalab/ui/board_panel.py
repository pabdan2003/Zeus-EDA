"""Board-level DC supply and firmware serial console."""
from PyQt6.QtCore import QTimer, Qt
from PyQt6.QtWidgets import (QCheckBox, QComboBox, QDialog, QHBoxLayout, QLabel,
                             QLineEdit, QPlainTextEdit, QPushButton, QVBoxLayout)
from .board_power import AVR, PICO


class SerialMonitor(QDialog):
    def __init__(self, parent, item, runner):
        super().__init__(parent)
        self.setWindowTitle(item.name + ' · ' + self.tr('Serial monitor'))
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.resize(600, 390)
        layout = QVBoxLayout(self)
        ports = QComboBox()
        profile = item.external_definition['id']
        names = ['USB ↔ UART0 · RX D0 / TX D1', 'UART1 · RX D19 / TX D18',
                 'UART2 · RX D17 / TX D16', 'UART3 · RX D15 / TX D14']
        if profile == PICO:
            names[0] = 'MicroPython · print / input'
        if profile == 'avr-32u4-usb':
            names[1] = 'UART1 · RX D0 / TX D1 (Serial1)'
        for port in runner.serial_ports:
            ports.addItem(names[port], port)
        layout.addWidget(ports)
        log = QPlainTextEdit()
        log.setReadOnly(True)
        layout.addWidget(log)
        row = QHBoxLayout()
        line = QLineEdit()
        lf = QCheckBox('LF')
        lf.setChecked(True)
        lf.setVisible(profile != PICO)
        send = QPushButton(self.tr('Send'))
        send.setAutoDefault(False)
        for control in (line, lf, send):
            row.addWidget(control)
        layout.addLayout(row)
        status = QLabel()
        layout.addWidget(status)
        self.last = None

        def refresh():
            data = runner.serial_read(ports.currentData())
            if data != self.last:
                self.last = data
                bar = log.verticalScrollBar()
                old, end = bar.value(), bar.maximum()
                log.setPlainText(data.decode('utf8', errors='replace'))
                bar.setValue(bar.maximum() if old == end else old)

        def write():
            data = (line.text() + ('\n' if lf.isChecked() else '')).encode()
            if data and runner.serial_send(ports.currentData(), data):
                line.clear()
                status.clear()
            else:
                status.setText(self.tr('Cannot send. Check firmware, supply and serial buffer.'))

        send.clicked.connect(write)
        line.returnPressed.connect(write)
        ports.currentIndexChanged.connect(refresh)
        timer = QTimer(self)
        timer.timeout.connect(refresh)
        timer.start(100)
        refresh()


def add_board_controls(widget, item, runner, simulation):
    config = getattr(item, 'external_definition', None) or {}
    profile = config.get('id')
    if profile not in AVR and profile != PICO:
        return
    layout = widget.layout()
    choice = QComboBox()
    for key, title in [('auto', 'Auto · VSYS / USB' if profile == PICO else 'Auto · VIN / USB'),
                       ('usb', 'USB 5 V'), ('external', 'External only')]:
        choice.addItem(SerialMonitor.tr(title), key)
    choice.setCurrentIndex(max(0, choice.findData(config.get('supply_mode', 'auto'))))
    layout.addWidget(choice)
    state = QLabel()
    state.setWordWrap(True)
    layout.addWidget(state)

    def change():
        if item.scene():
            item.scene().push_undo()
        item.external_definition = dict(item.external_definition, supply_mode=choice.currentData())
        if simulation._sim_running:
            simulation._tick_simulation()

    def update():
        if simulation._sim_running or getattr(simulation, '_avr_step_item', None) is item:
            state.setText(f"{getattr(item, 'board_status', '—')} · {getattr(item, 'board_voltage', 0.):.3f} V")
        else:
            state.setText(SerialMonitor.tr('Supply · DC simulation stopped'))

    choice.currentIndexChanged.connect(change)
    widget.update_supply = update
    update()
    if getattr(runner, 'serial_ports', ()):
        button = QPushButton(SerialMonitor.tr('Serial monitor…'))
        button.clicked.connect(lambda: SerialMonitor(widget, item, runner).show())
        layout.addWidget(button)
