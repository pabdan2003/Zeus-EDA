import pytest

from nodalab.engine import MNASolver, Resistor, VoltageSource, CurrentSource
from nodalab.engine.native_dc import source_sweep


def test_dc_sweep_solves_the_selected_source_and_preserves_the_original():
    source = VoltageSource('V1', 'in', '0', 20.)
    devices = [source, Resistor('R1', 'in', 'out', 1000.), Resistor('R2', 'out', '0', 1000.)]
    rows, cancelled = source_sweep(MNASolver(), devices, 'V1', 10., -10., 5, 'out')
    assert not cancelled and source.V == 20.
    assert [row[0] for row in rows] == pytest.approx([10., 5., 0., -5., -10.])
    assert [row[1] for row in rows] == pytest.approx([5., 2.5, 0., -2.5, -5.])


def test_dc_current_sweep_honors_cancellation():
    source = CurrentSource('I1', '0', 'n', .02)
    devices = [source, Resistor('R1', 'n', '0', 1000.)]
    checks = iter((False, False, True))
    rows, cancelled = source_sweep(MNASolver(), devices, 'I1', 0., .003, 4, 'n',
                                   lambda: next(checks))
    assert cancelled and source.I_val == .02
    assert [row[1] for row in rows] == pytest.approx([0., 1.])
