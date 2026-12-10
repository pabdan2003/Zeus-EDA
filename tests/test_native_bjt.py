import numpy as np

from nodalab.engine import BJT, Capacitor, MNASolver, OpAmp, Resistor, VoltageSource, VoltageSourceAC


def test_bjt_transient_resume_matches_uninterrupted_steps():
    def circuit():
        parts = [VoltageSource('Vcc', 'vcc', '0', 12.0),
                 VoltageSourceAC('Vin', 'in', '0', 0.05, 1000, mode='peak')]
        for index in range(8):
            b, c, e, out = (f'{pin}{index}' for pin in ('b', 'c', 'e', 'out'))
            parts.extend([
                Resistor(f'Rt{index}', 'vcc', b, 100000.0),
                Resistor(f'Rb{index}', b, '0', 15000.0),
                Resistor(f'Rc{index}', 'vcc', c, 3300.0),
                Resistor(f'Re{index}', e, '0', 2200.0),
                BJT(f'Q{index}', c, b, e),
                Capacitor(f'C{index}', 'in', b, 10e-9),
                OpAmp(f'U{index}', out, c, out),
            ])
        return parts

    dt = 2 ** -18
    options = dict(dt=dt, dt_max=dt, adaptive=False)
    solver = MNASolver()
    expected = solver.solve_transient(circuit(), t_stop=10 * dt, **options)
    parts = circuit()
    initial = solver.solve_transient(parts, t_stop=4 * dt, **options)
    assert initial['success'], initial['error']
    state = initial['final_state']
    resumed = solver.solve_transient(parts, t_stop=6 * dt, t_start=state['t'],
                                     initial_state=state, **options)
    assert expected['success'], expected['error']
    assert resumed['success'], resumed['error']
    np.testing.assert_array_equal(resumed['time'], expected['time'][4:])
    for kind in ('voltages', 'branch_currents'):
        for name, waveform in expected[kind].items():
            np.testing.assert_allclose(resumed[kind][name], waveform[4:], rtol=1e-7, atol=1e-8)
