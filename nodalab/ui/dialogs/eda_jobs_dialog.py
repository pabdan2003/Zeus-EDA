"""Tools menu for SystemVerilog and chip verification."""
from math import isfinite
from pathlib import Path

from PyQt6.QtCore import Qt, QThread, QUrl, pyqtSignal
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout, QLabel,
    QMessageBox, QPlainTextEdit, QPushButton, QVBoxLayout,
)

from nodalab.engine.native_eda_jobs import RtlSession, job_passed, load_eda_project, run_eda_job
from nodalab.engine.native_exchange import inspect_exchange
from nodalab.ui.dialogs.eda_exchange_dialog import ExchangeDialog


class EdaWorker(QThread):
    result = pyqtSignal(object, str)

    def __init__(self, task, parent):
        super().__init__(parent)
        self.task = task

    def run(self):
        try:
            self.result.emit(self.task(), '')
        except (OSError, ValueError, RuntimeError, TypeError) as error:
            self.result.emit(None, str(error))


class EdaJobDialog(QDialog):
    def __init__(self, parent, project, kind, directory):
        super().__init__(parent)
        titles = {'testbench': self.tr('SystemVerilog testbench'),
                  'asic': self.tr('ASIC verification'), 'synthesis': self.tr('RTL synthesis'),
                  'physical': self.tr('ASIC placement and routing'), 'power': self.tr('Power-grid reliability')}
        self.setWindowTitle(titles[kind])
        self.resize(760, 550)
        self.setModal(True)
        layout = QVBoxLayout(self)
        self.status = QLabel(self.tr('Running external tools…'))
        layout.addWidget(self.status)
        self.log = QPlainTextEdit(readOnly=True)
        layout.addWidget(self.log)
        self.traces = QComboBox()
        self.traces.hide()
        layout.addWidget(self.traces)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.reject)
        self.close_button = buttons.button(QDialogButtonBox.StandardButton.Close)
        self.close_button.setEnabled(False)
        self.folder = buttons.addButton(self.tr('Open output folder'), QDialogButtonBox.ButtonRole.ActionRole)
        self.folder.setEnabled(False)
        self.trace = buttons.addButton(self.tr('Open trace'), QDialogButtonBox.ButtonRole.ActionRole)
        self.sim = buttons.addButton(self.tr('Simulate PEX…'), QDialogButtonBox.ButtonRole.ActionRole)
        self.sim.hide()
        self.trace.hide()
        self.trace.clicked.connect(self._open_trace)
        layout.addWidget(buttons)
        self.worker = EdaWorker(lambda: run_eda_job(project, kind, directory), self)
        self.worker.result.connect(self._finished)
        self.worker.finished.connect(lambda: self.close_button.setEnabled(True))
        self.worker.start()

    def reject(self):
        if not self.worker.isRunning():
            super().reject()

    def _finished(self, result, error):
        if error:
            self.status.setText(self.tr('The job failed.'))
            self.log.setPlainText(error)
            return
        self.folder.clicked.connect(
            lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(result['folder'])))
        self.folder.setEnabled(True)
        self.status.setText(self.tr('Checks passed.') if job_passed(result)
                            else self.tr('Check the findings and tool logs.'))
        if 'compile' in result:
            sections = [(self.tr('Compilation'), result['compile'])]
            for run in result['runs']:
                label = self.tr('Simulation') if run['seed'] is None else self.tr('Seed {seed}').format(seed=run['seed'])
                sections.append((label, run['report']))
            if result['coverage'] and result['coverage']['report']:
                sections.append((self.tr('Coverage'), result['coverage']['report']))
            log = self._reports(sections)
            if result['coverage'] and result['coverage']['info']:
                log = result['coverage']['info'] + '\n\n' + log
            for path in result['traces']:
                self.traces.addItem(Path(path).name, path)
            if self.traces.count():
                self.trace.show()
                self.traces.show()
        elif 'status' in result:
            artifacts = result.get('artifacts', {k: result[k] for k in ('netlist', 'statistics') if result.get(k)})
            log = '\n'.join(artifacts.values()) + '\n\n' + self._reports([(self.windowTitle(), result['report'])])
            if result.get('trials'):
                rows = []
                for t in result['trials']:
                    mark = '✓' if result['selected'] == t['profile'] else ' '
                    metrics = (f"{t['area_um2']:.2f} µm²   {1e6*t['watts']:.2f} µW   "
                               f"setup {t['setup_ns']:.3f} ns   hold {t['hold_ns']:.3f} ns"
                               if t['valid'] else '×')
                    rows.append(f"{mark} {t['profile']}   {metrics}")
                log = '\n'.join(rows) + '\n\n' + log
        elif 'worst_drop_v' in result:
            lines = [self.tr('Worst IR drop: {mv:.4g} mV').format(mv=result['worst_drop_v'] * 1000),
                     self.tr('Current-density violations: {count}').format(count=result['current_density_violations'])]
            lines.extend(f'{node}: {drop * 1000:.4g} mV' for node, drop in result['node_drop_v'].items())
            log = '\n'.join(lines)
        else:
            lines = [f"{result['pdk']} · {result['revision']}"]
            if result['klayout']:
                lines.append(result['klayout'])
            parts = []
            for check in result['drc'] or []:
                count = check['violations']
                lines.append(f"DRC · {check['deck']} · {count if count is not None else check['error']}")
                parts.append((check['deck'], check['report']))
            if check := result['lvs']:
                states = {'match': self.tr('Match'), 'mismatch': self.tr('Mismatch'), 'error': self.tr('Tool error')}
                lines.append(f"LVS · {states[check['status']]}")
                parts.append(('LVS', check['report']))
            if check := result['pex']:
                state = self.tr('Extracted') if check['netlist'] else self.tr('Tool error')
                if check['netlist']:
                    from ..pex_preview import preview
                    self.sim.clicked.connect(lambda _, path=check['netlist']: preview(self,path))
                    self.sim.show()
                lines.append(check["kpex"])
                lines.append(f"PEX · {state} · R: {check['resistor_cards']} · C: {check['capacitor_cards']}")
                parts.append(('PEX', check['report']))
            log = '\n'.join(lines) + '\n\n' + self._reports(parts)
        self.log.setPlainText(log)

    def _reports(self, sections):
        lines = []
        for name, report in sections:
            status = (self.tr('Timed out') if report['timed_out'] else
                      self.tr('Exit status {code}').format(code=report['status']))
            lines.extend((f'{name} · {status}', report['stdout'], report['stderr']))
        return '\n'.join(lines)

    def _open_trace(self):
        try:
            with open(self.traces.currentData(), 'rb') as trace:
                result = inspect_exchange(trace.read(64 * 1024 * 1024 + 1), 'vcd')
            ExchangeDialog(result, 'vcd', self).exec()
        except (ValueError, OSError, RuntimeError) as error:
            QMessageBox.warning(self, self.tr('VCD trace'), str(error))


class RtlSchematicDialog(QDialog):
    def __init__(self, parent, project):
        super().__init__(parent)
        self.simulation = parent.simulation
        self.scenes = tuple(sheet['scene'] for sheet in self.simulation._schematic_sheets())
        self.mapped = {net for port in project['ports'] for net in port['nets']}
        self.inputs = {net for port in project['ports'] if port['direction'] == 'input'
                       for net in port['nets']}
        self.session = None
        self.multiclock = bool(project.get('clocks'))
        firmware = project.get('firmware')
        self.avr = None
        if firmware is not None:
            items, _ = self.simulation._get_sim_context()
            matches = [item for item in items if item.name == firmware and
                       getattr(item, 'external_backend', '').startswith('avr-')]
            if len(matches) != 1:
                raise ValueError(self.tr('Select an AVR reference in the firmware field.'))
            self.avr = matches[0]
        self.avr_time = None
        self.drivers = {}
        self.last_time = None
        self.setWindowTitle(self.tr('RTL schematic co-simulation'))
        self.resize(590, 390)
        layout = QVBoxLayout(self)
        self.status = QLabel(self.tr('Compiling the RTL bridge…'))
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.log = QPlainTextEdit(readOnly=True)
        self.log.setMaximumBlockCount(5000)
        layout.addWidget(self.log)
        buttons = QHBoxLayout()
        layout.addLayout(buttons)
        label = (self.tr('Advance an AVR instruction') if self.avr else
                 self.tr('Advance to next clock edge') if self.multiclock else self.tr('Advance one clock cycle'))
        self.step = QPushButton(label)
        self.step.setEnabled(False)
        self.step.clicked.connect(self._step)
        buttons.addWidget(self.step)
        close = QPushButton(self.tr('Close'))
        close.clicked.connect(self.reject)
        buttons.addStretch()
        buttons.addWidget(close)
        self.worker = EdaWorker(lambda: RtlSession(project), self)
        self.worker.result.connect(self._ready)
        self.finished.connect(self._release)
        self.worker.start()

    def _ready(self, session, error):
        self.session = session
        self.step.setEnabled(session is not None)
        self.status.setText(error or self.tr('Ready. Toggle schematic inputs and advance the clock.'))

    def _step(self):
        try:
            if tuple(s['scene'] for s in self.simulation._schematic_sheets()) != self.scenes:
                raise ValueError(self.tr('The active schematic changed. Open a new RTL session.'))
            if self.avr is None:
                self._advance_rtl(edge=self.multiclock)
            else:
                self._advance_avr()
        except (OSError, ValueError, RuntimeError) as error:
            self.status.setText(str(error))
            self.step.setEnabled(False)

    def _advance_avr(self):
        if self.avr_time is None:
            if self.simulation._sim_running or self.simulation._avr_step_item is not None:
                raise ValueError(self.tr('Stop the active simulation before stepping RTL.'))
            self.simulation._avr_rtl_owner = self
        elif self.simulation._avr_rtl_owner is not self:
            raise ValueError(self.tr('The firmware session stopped. Open a new RTL session.'))

        def before_commit(deadline):
            for _ in range(4096):
                if self.session.next_edge_ps() >= deadline:
                    return self.drivers
                self._advance_rtl(edge=True)
            raise ValueError(self.tr('Too many RTL edges in one AVR instruction.'))

        self.avr_time = self.simulation.step_avr(self.avr, rtl_drivers=self.drivers,
                                                 before_commit=before_commit, owner=self)
        if self.session.next_edge_ps() == self.avr_time:
            self._advance_rtl(edge=True)
        self.log.appendPlainText(f'AVR · {self.avr_time} ps')

    def _advance_rtl(self, *, edge):
        before, _ = self.simulation.sample_rtl_circuit(self.mapped, self.drivers, owner=self)
        values = {net: before[net] for net in self.inputs if net in before and isfinite(before[net])}
        answer = self.session.edge(values) if edge else self.session.step(values)
        voltages, pins = self.simulation.sample_rtl_circuit(self.mapped, answer['drivers'], owner=self)
        self.drivers = answer['drivers']
        elapsed = answer['seconds']
        start = 0.0 if self.last_time is None else self.last_time
        times = [start, elapsed, elapsed]
        self.last_time = elapsed
        waveforms = {net: [before.get(net, voltage), before.get(net, voltage), voltage]
                     for net, voltage in voltages.items() if net in self.mapped}
        self.simulation._push_to_open_instruments({'time': times, 'voltages': waveforms}, pins)
        if edge:
            changed = ', '.join(f"{c['port']} {'↑' if c['high'] else '↓'}" for c in answer['changes'])
            line = f"{answer['time_ps']} ps · {changed}"
        else:
            line = self.tr('Cycle {cycle} · {seconds:.9g} s').format(**answer)
        readings = [f'{net} = {bit}' + (f' ({voltages[net]:.4g} V)' if net in voltages else '')
                    for net, bit in sorted(answer['logic'].items())]
        self.log.appendPlainText(line + '   ' + '   '.join(readings))
        self.status.setText(line)

    def reject(self):
        if not self.worker.isRunning():
            super().reject()

    def _release(self):
        if getattr(self.simulation, '_avr_rtl_owner', None) is self:
            self.simulation.stop_avr_step(self.avr)
            self.simulation._avr_rtl_owner = None
        if self.session is not None:
            self.session.close()
            self.session = None


def open_eda_project_dialog(parent, kind):
    names = {
        'testbench': parent.tr('Run SystemVerilog testbench…'),
        'rtl': parent.tr('RTL schematic co-simulation…'),
        'asic': parent.tr('Run ASIC verification…'),
        'synthesis': parent.tr('Run RTL synthesis…'),
        'physical': parent.tr('Run ASIC placement and routing…'),
        'power': parent.tr('Analyze power-grid reliability…'),
    }
    title = names[kind]
    path, _ = QFileDialog.getOpenFileName(parent, title, '', parent.tr('EDA project (*.json)'))
    if not path:
        return
    try:
        project = load_eda_project(path, kind)
        if kind == 'rtl':
            active = getattr(parent, '_rtl_schematic_dialog', None)
            if active is not None and active.isVisible():
                active.raise_()
                return
            dialog = RtlSchematicDialog(parent, project)
            parent._rtl_schematic_dialog = dialog
            dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            dialog.destroyed.connect(lambda: setattr(parent, '_rtl_schematic_dialog', None))
            dialog.show()
        else:
            destination = QFileDialog.getExistingDirectory(parent, parent.tr('Select output folder'),
                                                           str(Path(path).parent))
            if destination:
                EdaJobDialog(parent, project, kind, destination).exec()
    except (KeyError, TypeError, ValueError, OSError, RuntimeError) as error:
        QMessageBox.warning(parent, title, str(error))
