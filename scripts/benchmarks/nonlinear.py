"""Measure the Rust analog engine on repeatable DC, AC and transient workloads."""
import argparse
import os
from pathlib import Path
from statistics import median
import sys
from time import perf_counter

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from nodalab.engine import BJT, Capacitor, MNASolver, MOSFET, OpAmp, Resistor
from nodalab.engine import VoltageSource, VoltageSourceAC
from nodalab.engine.native_library import load_engine_library


def circuit(stages, mixed=False):
    parts = [VoltageSource('Vcc', 'vcc', '0', 12.0),
             VoltageSourceAC('Vin', 'in', '0', 0.05, 1000.0, mode='peak')]
    if mixed:
        parts.append(VoltageSource('Vee', 'vee', '0', -12.0))
    previous = 'in'
    for index in range(stages):
        base, emitter, collector, output = [f'{pin}{index}' for pin in ('b', 'e', 'c', 'out')]
        pnp = mixed and index % 2
        supply = 'vee' if pnp else 'vcc'
        parts.extend([
            Resistor(f'Rtop{index}', supply, base, 100000.0),
            Resistor(f'Rbottom{index}', base, '0', 15000.0),
            Resistor(f'Re{index}', emitter, '0', 2200.0),
            Resistor(f'Rc{index}', supply, collector, 3300.0),
            BJT(f'Q{index}', collector, base, emitter, 'PNP' if pnp else 'NPN'),
            OpAmp(f'U{index}', output, collector, output),
            Capacitor(f'Ccouple{index}', 'in' if mixed else previous, base, 10e-9),
            Capacitor(f'Cfilter{index}', collector, '0', 1e-9),
            Resistor(f'Rload{index}', output, '0', 10000.0),
        ])
        if mixed and not pnp:
            parts.append(MOSFET(f'M{index}', collector, base, '0', Kn=1e-4))
        previous = output
    return parts


def measure(name, analyze, repeat):
    def run():
        result = analyze()
        if not result['success']:
            raise RuntimeError(result['error'])
        return result

    run()
    times = []
    for _ in range(repeat):
        start = perf_counter()
        result = run()
        times.append((perf_counter() - start) * 1000)
    detail = f' | {result["steps"]} accepted steps' if 'steps' in result else ''
    print(f'{name}: {median(times):.2f} ms{detail}')


def transient(stages, mixed, steps):
    warmup = MNASolver().solve_transient(circuit(stages, mixed), t_stop=0.0, dt=5e-6)
    if not warmup['success']:
        raise RuntimeError(warmup['error'])
    return lambda: MNASolver().solve_transient(
        circuit(stages, mixed), t_stop=0.0005, dt=5e-6, dt_max=5e-6,
        max_steps=steps, initial_state=warmup['final_state'])


def ac_sweep():
    parts = [VoltageSourceAC('Vin', 'in', '0', 1, 1000)]
    previous = 'in'
    for index in range(512):
        node = f'n{index}'
        parts.extend([Resistor(f'R{index}', previous, node, 1000),
                      Capacitor(f'C{index}', node, '0', 1e-7)])
        previous = node
    return MNASolver().solve_ac(parts, 100, 10000, points=40)


def live(ticks):
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from benchmark_simulation import QApplication, QObject, SolverOnlyController, measure_live

    app = QApplication.instance() or QApplication([])
    for mixed in (False, True):
        window = QObject()
        controller = SolverOnlyController(window)
        controller._live_components = circuit(128, mixed)
        controller._live_freq = 1000.0
        controller._live_nr_max = 40
        p95, advance, steps = measure_live(controller, ticks)
        total_ms = controller._live_state['t'] * 1000
        print(f'Live, {len(controller._live_components)} components: {p95:.2f} ms p95 | '
              f'{advance:.4f} ms simulated/tick | {steps:g} steps/tick | '
              f'{total_ms:.4f} ms simulated over {ticks} ticks + warm-up')
    app.processEvents()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repeat', type=int, default=5)
    parser.add_argument('--steps', type=int, default=120)
    parser.add_argument('--ticks', type=int, default=0)
    args = parser.parse_args()
    if min(args.repeat, args.steps) < 1 or args.ticks < 0:
        parser.error('--repeat and --steps must be positive, and --ticks nonnegative')
    load_engine_library()
    measure('DC, 578 components', lambda: MNASolver().solve_dc(circuit(64)), args.repeat)
    measure('AC, 512 RC stages and 40 points', ac_sweep, args.repeat)
    for stages, mixed in ((16, False), (64, False), (128, False), (128, True)):
        label = f'Transient, {len(circuit(stages, mixed))} components'
        measure(label, transient(stages, mixed, args.steps), args.repeat)
    if args.ticks:
        live(args.ticks)


if __name__ == '__main__':
    main()
