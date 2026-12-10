"""Measure NODALAB's batch simulation and live solver on repeatable workloads.

Run from the checkout with: python scripts/benchmark_simulation.py
The live measurements use the real controller tick without canvas or scope
painting. Compare simulated time advanced as well as wall time because the
solver can return a partial tick when it reaches its CPU budget.
"""
import argparse
import os
from pathlib import Path
import platform
from statistics import median
import sys
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import numpy as np
import scipy
from PyQt6.QtCore import QObject
from PyQt6.QtWidgets import QApplication

from main import MainWindow

from nodalab.engine import ADC, Capacitor, DigitalSimulator, MNASolver
from nodalab.engine import MixedSignalInterface, Resistor, VoltageSource, VoltageSourceAC
from nodalab.engine.components import Timer555Analog
from nodalab.ui.simulation_controller import SimulationController


def rc_ladder(stages):
    components = [VoltageSourceAC('Vin', 'in', '0', 1.0, 1000.0, mode='peak')]
    previous = 'in'
    for index in range(stages):
        node = f'n{index}'
        components.extend([
            Resistor(f'R{index}', previous, node, 1000.0),
            Capacitor(f'C{index}', node, '0', 1e-7),
        ])
        previous = node
    return components


def timer_555():
    return [
        VoltageSource('V1', 'vcc', '0', 5.0),
        Resistor('R1', 'vcc', 'disch', 1000.0),
        Resistor('R2', 'disch', 'cap', 15000.0),
        Capacitor('C1', 'cap', '0', 1e-6),
        Timer555Analog('U1', '0', 'cap', 'out', 'vcc', '0', 'cap', 'disch', 'vcc'),
        Resistor('load', 'out', '0', 1e6),
    ]


def transient(components, duration):
    result = MNASolver().solve_transient(components(), t_stop=duration, dt=1e-5)
    if not result['success']:
        raise RuntimeError(result['error'])
    return result['steps'] + 1


def mixed_rc_adc():
    interface = MixedSignalInterface(MNASolver(), DigitalSimulator(), rc_ladder(1))
    interface.add_adc(ADC('ADC1', node='n0', bits=8, vref=1.0))
    result = interface.run(t_stop=0.01, dt_analog=1e-5)
    if not result.success or not result.adc_samples.get('ADC1'):
        raise RuntimeError(result.error or 'The ADC produced no samples')
    return len(result.t)


class SolverOnlyController(SimulationController):
    """Exercise the live solver with the actual controller timings."""

    def _push_to_open_instruments(self, result):
        self.last_result = result

    def _update_items_from_live(self, result):
        pass

    def _refresh_live_panel(self, result):
        pass


def live_stats(components, frequency, adaptive, ticks):
    window = QObject()
    controller = SolverOnlyController(window)
    controller._live_components = components()
    controller._live_freq = frequency
    controller._live_adaptive = adaptive
    controller._live_nr_max = 40 if adaptive else 20
    return measure_live(controller, ticks)


def measure_live(controller, ticks):
    controller._tick_live_transient()  # Warm up and start timing with a saved state.

    elapsed_ms, advanced_ms, steps = [], [], []
    for _ in range(ticks):
        previous_time = controller._live_state['t']
        start = perf_counter()
        controller._tick_live_transient()
        elapsed_ms.append((perf_counter() - start) * 1000)
        advanced_ms.append((controller._live_state['t'] - previous_time) * 1000)
        steps.append(controller.last_result['steps'])

    return np.percentile(elapsed_ms, 95), median(advanced_ms), median(steps)


def live_project(ticks):
    window = MainWindow()
    controller = SolverOnlyController(window)
    window.simulation = controller
    try:
        window._open_circuit(str(ROOT / 'examples' / 'active-filters.csin'))
        controller._toggle_simulation(True)
        controller._sim_timer.stop()
        if controller._sim_mode != 'live_transient':
            raise RuntimeError('The active-filters example did not start a live transient')
        return measure_live(controller, ticks)
    finally:
        window.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repeat', type=int, default=7, help='Timed runs per batch case')
    parser.add_argument('--ticks', type=int, default=100, help='Timed ticks per live case')
    args = parser.parse_args()
    if min(args.repeat, args.ticks) < 1:
        parser.error('--repeat and --ticks must be positive')

    print(f'{platform.system()} {platform.machine()} | Python {platform.python_version()}'
          f' | NumPy {np.__version__} | SciPy {scipy.__version__}')
    batch_cases = [
        ('RC 1', lambda: transient(lambda: rc_ladder(1), 0.01)),
        ('RC 64', lambda: transient(lambda: rc_ladder(64), 0.01)),
        ('555', lambda: transient(timer_555, 0.1)),
        ('RC + ADC', mixed_rc_adc),
    ]
    print(f'\nBatch ({args.repeat} runs): median ms | output samples')
    for name, run in batch_cases:
        expected_samples = run()
        durations = []
        for _ in range(args.repeat):
            start = perf_counter()
            samples = run()
            durations.append((perf_counter() - start) * 1000)
            if samples != expected_samples:
                raise RuntimeError(f'{name}: inconsistent sample count')
        print(f'{name:10} {median(durations):9.2f} ms | {expected_samples:6d}')

    app = QApplication.instance() or QApplication([])
    print(f'\nLive solver ({args.ticks} ticks): p95 ms | median simulated ms | median steps')
    live_cases = [
        ('RC 1', lambda: rc_ladder(1), 1000.0, False),
        ('RC 64', lambda: rc_ladder(64), 1000.0, False),
        ('555', timer_555, 100.0, True),
    ]
    for name, components, frequency, adaptive in live_cases:
        p95, advance, steps = live_stats(components, frequency, adaptive, args.ticks)
        print(f'{name:14} {p95:9.2f} ms | {advance:9.3f} ms | {steps:6.1f}')
    p95, advance, steps = live_project(args.ticks)
    app.processEvents()
    print(f'{"active-filters":14} {p95:9.2f} ms | {advance:9.3f} ms | {steps:6.1f}')


if __name__ == '__main__':
    main()
