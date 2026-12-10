"""Measure Rust event propagation and optional Python event materialization."""
import argparse
import json
from pathlib import Path
from statistics import median
import subprocess
import sys
from time import perf_counter

try:
    import resource
except ImportError:
    resource = None

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from nodalab.engine.digital_engine import BUF, BinaryCounter, DigitalSimulator, RAM, ShiftRegister


def rss_mib():
    if resource is None:
        return None
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak / (2**20 if sys.platform == 'darwin' else 2**10)


def run_case(case, width, edges, capture):
    sim = DigitalSimulator()
    if case == 'fanout':
        for i in range(width):
            sim.add(BUF(f'B{i}', 'clk', f'Q{i}'))
    else:
        for i in range(width):
            sim.add(BinaryCounter(f'C{i}', 8, 'clk', q_prefix=f'C{i}_'))
            sim.add(ShiftRegister(f'S{i}', 4, f'C{i}_0', 'clk', f'S{i}_'))
            sim.add(RAM(f'R{i}', [f'C{i}_1'], [f'S{i}_0'], f'R{i}_', 'clk', 'wr', data_bits=1))
        sim.set_input('wr', 1)
    for edge in range(edges):
        sim.set_input('clk', edge % 2, at=edge * 1e-6)

    starting_peak = rss_mib()
    start = perf_counter()
    until = (edges + 1) * 1e-6
    if capture:
        events = sim.run(until)
        count = len(events)
    else:
        count = sim.advance(until)
    elapsed = (perf_counter() - start) * 1000
    ending_peak = rss_mib()

    assert count == sim.events_count
    if case == 'fanout':
        assert count == edges * (width + 1)
        assert sim.final_value('Q0') == sim.final_value(f'Q{width-1}') == (edges - 1) % 2
    else:
        assert sim.components[0].count == (edges // 2) % 256
        assert sim.components[-3].count == (edges // 2) % 256
    return count, elapsed, None if ending_peak is None else ending_peak - starting_peak


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--case', choices=('fanout', 'sequential'), default='fanout')
    parser.add_argument('--width', type=int, default=10_000, help='Buffers or sequential blocks')
    parser.add_argument('--edges', type=int, default=100)
    parser.add_argument('--repeat', type=int, default=3)
    parser.add_argument('--capture', action='store_true', help='Include creation of Python Event objects')
    parser.add_argument('--sample', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    if min(args.width, args.edges, args.repeat) < 1:
        parser.error('--width, --edges and --repeat must be positive')
    if args.sample:
        print(json.dumps(run_case(args.case, args.width, args.edges, args.capture)))
        return

    command = [sys.executable, __file__, '--sample', '--case', args.case,
               '--width', str(args.width), '--edges', str(args.edges)]
    if args.capture:
        command.append('--capture')
    samples = [json.loads(subprocess.check_output(command, text=True)) for _ in range(args.repeat)]
    count, times, rss = zip(*samples)
    mode = 'run' if args.capture else 'advance'
    memory = f' | +{median(rss):.1f} MiB peak RSS' if rss[0] is not None else ''
    print(f'{args.case} {mode}: {count[0]:,} events | {median(times):.1f} ms median{memory}')


if __name__ == '__main__':
    main()
