import json
from pathlib import Path

import numpy as np
import pytest

from nodalab.engine import MNASolver, components as c
from nodalab.engine.native_netlist import AC, BE, DC, NEWTON, RAMP, TRAP
from nodalab.engine.native_netlist import prepare_netlist
from nodalab.engine.native_sparse import factor_real_dense, solve_real_dense


def builtins():
    return [
        c.Resistor('R', 'in', 'out', 2200),
        c.Switch('S', 'a', '0', closed=True),
        c.SPDT('S2', 'a', 'b', 'c', position=True),
        c.SPDT3('S3', 'b', 'c', 'd', position=-1),
        c.DPDT('S4', 'a', 'b', 'c', 'd', 'e', 'f', position=False),
        c.Relay('RE', 'supply', '0', 'a', 'b'),
        c.VoltageSource('Vdc', 'supply', '0', 5),
        c.CurrentSource('I', 'out', '0', 0.001),
        c.Capacitor('C', 'out', 'ref', 1e-7),
        c.Timer555Analog('T', '0', 'trigger', 'timer', 'supply', 'ctrl', 'thresh',
                         'discharge', 'supply'),
        c.Inductor('L', 'coil', '0', 1e-3),
        c.Impedance('Z', 'out', 'coil', 100 + 20j),
        c.VoltageSourceAC('Vac', 'in', '0', 1, 1000, phase_deg=17, waveform='square'),
        c.Diode('D', 'base', '0', series_resistance=0.5, reverse_knee=2, reverse_resistance=200),
        c.BJT('Q', 'collector', 'base', '0', 'PNP'),
        c.MOSFET('M', 'drain', 'gate', 'source', 'PMOS', lam=0.02),
        c.PoweredAnalogOutput('A', 'output', 'supply', '0', n_p='in', n_n='out',
                             gain=2, offset=0.1, high_headroom=0.4),
        c.OpAmp('U', 'amp', 'in', 'out', 'ref'),
        c.Potentiometer('P', 'ref', '0', wiper=0.3),
        c.Transformer('X', 'in', '0', 'secondary', 'ref', ratio=2),
    ]


@pytest.mark.parametrize('mode', [DC, RAMP, NEWTON, AC, TRAP, BE])
def test_native_netlist_stamps_every_builtin_model(mode):
    parts = builtins()
    classes = {cls for cls in vars(c).values()
               if isinstance(cls, type) and cls.__module__ == c.__name__
               and cls is not c.Component and issubclass(cls, c.Component)}
    # The original migration matrices predate FixedRegulator; its electrical
    # behavior is checked separately under load and in dropout.
    assert {type(part) for part in parts} | {c.FixedRegulator} == classes
    nodes, branches, size = MNASolver()._build_maps(parts)
    x = np.linspace(-0.4, 0.6, size)
    x[nodes['supply']] = 5.0
    caps, inds = {'C': (0.13, 1e-4)}, {'L': (2e-3, 0.07)}
    netlist = prepare_netlist(parts, nodes, branches, size, mode, caps, inds)
    if mode in (TRAP, BE):
        netlist.prepare(x)
    value = 2 * np.pi * 1234 if mode == AC else 0.5 if mode in (RAMP, NEWTON) else 2e-4
    matrix, rhs = netlist.assemble(mode, value, 1e-5, x)
    if mode in (TRAP, BE):
        matrix[np.arange(len(nodes)), np.arange(len(nodes))] += 1e-9

    # Matrices recorded at the end of the migration before deleting the
    # reference assembler. The fixture contains data, not an alternate solver.
    path = Path(__file__).with_name('data') / 'analog_stamps.json'
    reference = json.loads(path.read_text())[mode]
    for result, (shape, entries) in zip((matrix, rhs), reference):
        expected = np.zeros(shape, dtype=result.dtype)
        for index, real, imaginary in entries:
            expected.flat[index] = complex(real, imaginary) if mode == AC else real
        np.testing.assert_allclose(result, expected, rtol=1e-11, atol=1e-12)


@pytest.mark.parametrize('nominal,dropout,supply,expected', [
    (5, 2, 9, 5),
    (12, 2, 12.5, 10.5),
    (-12, 1.1, -18, -12),
    (-12, 1.1, -10, -8.9),
    (-12, 1.1, 12, 0),
])
def test_fixed_regulator_follows_polarity_and_dropout(nominal, dropout, supply, expected):
    result = MNASolver().solve_dc([
        c.VoltageSource('V1', 'in', '0', supply),
        c.FixedRegulator('U1', 'in', '0', 'out',
                         output=nominal, dropout=dropout, quiescent=0.003),
        c.Resistor('R1', 'out', '0', 1000),
    ])
    assert result['success'] and 'warning' not in result
    assert result['voltages']['out'] == pytest.approx(expected, abs=0.001)
    if expected:
        draw = abs(result['branch_currents']['V1'])
        assert draw == pytest.approx(abs(expected) / 1000 + 0.003, abs=1e-6)


def test_dense_native_lu_reuses_factors_and_rejects_a_zero_pivot():
    matrix = np.array([[0.0, 2.0, 1.0], [4.0, 3.0, -1.0], [2.0, 0.0, 4.0]])
    factor = factor_real_dense(matrix)
    assert factor is not None
    for rhs in (np.array([1.0, 2.0, 3.0]), np.array([-2.0, 3.0, 4.0])):
        expected = np.linalg.solve(matrix, rhs)
        np.testing.assert_allclose(factor.solve(rhs), expected)
        np.testing.assert_allclose(solve_real_dense(matrix, rhs), expected)
    matrix[1] = matrix[0]
    assert factor_real_dense(matrix) is None
    assert solve_real_dense(matrix, rhs) is None


def test_transient_samples_match_accepted_time_and_state():
    source = c.VoltageSourceAC('Vin', 'in', '0', 1.0, 500, mode='peak')
    parts = [source, c.Resistor('R', 'in', '0', 1000)]
    stop = 0.0005
    result = MNASolver().solve_transient(parts, t_stop=stop, dt=1e-5)
    assert result['success'], result['error']
    assert result['time'][-1] == pytest.approx(stop, abs=1e-8)
    expected = [source.waveform_at(t) for t in result['time']]
    np.testing.assert_allclose(result['voltages']['in'], expected, atol=1e-12)
    assert result['dt_stats']['mean'] == pytest.approx(np.diff(result['time']).mean())
    assert result['final_state']['x'][0] == result['voltages']['in'][-1]


def test_public_analyses_use_native_assembly_and_lu():
    solver = MNASolver()
    rc = [c.VoltageSourceAC('Vin', 'in', '0', 1, 1000, mode='peak'),
          c.Resistor('R', 'in', 'out', 1000), c.Capacitor('C', 'out', '0', 1e-7)]
    dc = [c.VoltageSource('V', 'vcc', '0', 12),
          c.Resistor('Rtop', 'vcc', 'b', 100_000),
          c.Resistor('Rbottom', 'b', '0', 15_000),
          c.Resistor('Rc', 'vcc', 'collector', 3300),
          c.Resistor('Re', 'emitter', '0', 2200),
          c.BJT('Q', 'collector', 'b', 'emitter')]

    for result in (solver.solve_dc(dc), solver.solve_ac_single(rc, 1000),
                   solver.solve_ac(rc, 100, 10_000, points=11),
                   solver.solve_transient(rc, t_stop=1e-4, dt=1e-5, adaptive=False)):
        assert result['success'], result['error']


def test_does_not_substitute_a_solver_for_an_unknown_analog_model():
    class ExternalResistor(c.Resistor):
        pass

    result = MNASolver().solve_dc([ExternalResistor('R1', 'in', '0', 1000)])
    assert result['success'] is False
    assert 'Unsupported analog model: R1 (ExternalResistor)' in result['error']


def test_missing_analog_library_has_actionable_error(monkeypatch):
    from nodalab.engine import native_library, native_netlist

    def unavailable(*args):
        raise OSError('missing test library')

    native_library.load_engine_library.cache_clear()
    native_netlist.load_netlist_kernel.cache_clear()
    try:
        monkeypatch.setattr(native_library.ctypes, 'CDLL', unavailable)
        result = MNASolver().solve_dc([c.Resistor('R1', 'in', '0', 1000)])
        assert result['success'] is False
        assert 'python scripts/build_native.py' in result['error']
    finally:
        native_library.load_engine_library.cache_clear()
        native_netlist.load_netlist_kernel.cache_clear()
