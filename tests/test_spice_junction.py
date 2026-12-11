import numpy as np
import pytest

from nodalab.engine import BJT, MNASolver, MOSFET, Resistor, VoltageSource, VoltageSourceAC
from nodalab.spice import parse_netlist


def test_bjt_depletion_and_transit_charge_have_the_correct_small_signal_capacitance():
    bjt = BJT('Q1', 'collector', 'base', '0', Is=1e-15, Cje=12e-12,
              Cjc=8e-12, Vje=.9, Vjc=.8, Mje=.4, Mjc=.33, Fc=.8, Tf=2e-9)
    bias, supply, f = .62, 4.0, 1e5
    devices = [bjt, VoltageSourceAC('IN', 'base', '0', 1., f, offset=bias),
               VoltageSource('VCC', 'collector', '0', supply, ac_voltage=0)]
    expected = bjt.Cje * (1 - bias / bjt.Vje)**-bjt.Mje
    expected += bjt.Cjc * (1 - (bias - supply) / bjt.Vjc)**-bjt.Mjc
    expected += bjt.Tf * bjt.Is * np.exp(bias / bjt.Vt) / bjt.Vt
    result = MNASolver().solve_ac_single(devices, f)
    assert result['success'], result['error']
    assert result['currents']['IN'].imag == pytest.approx(-2 * np.pi * f * expected, rel=1e-8)


@pytest.mark.parametrize('family,scale', [('NMOS', 1), ('PMOS', -1)])
def test_mosfet_overlap_is_scaled_by_instance_geometry(family, scale):
    mos = MOSFET('M1', 'drain', 'gate', '0', type_=family, Vth=scale * .8,
                 width=3e-6, length=4e-6, Cgso=3e-6, Cgdo=1e-6, Cgbo=2e-6)
    f = 1e6
    parts = [mos, VoltageSourceAC('IN', 'gate', '0', 1, f, offset=scale * 1.2),
             VoltageSource('VDD', 'drain', '0', scale * 4, ac_voltage=0)]
    result = MNASolver().solve_ac_single(parts, f)
    expected = (mos.Cgso + mos.Cgdo) * mos.width + mos.Cgbo * mos.length
    assert result['success'], result['error']
    assert result['currents']['IN'].imag == pytest.approx(-2 * np.pi * f * expected, rel=1e-9)


def test_imported_capacitance_parameters_and_resumed_transient_charge():
    parsed = parse_netlist("""* Reactive SPICE models
.param cap={10p+2p}
.model qmodel NPN(CJE=cap CJC=4p TF=2n VJE=.9 MJC=.4 FC=.6)
.model mmodel NMOS(VTO=.8 CGSO=1u CGDO=2u CGBO=3u CBD=4p PB=.8 MJ=.48)
Q1 col base 0 qmodel
M1 out gate 0 0 mmodel W=4u L=2u
""")
    assert parsed.warnings == []
    bjt, mos = [element.transistor_model for element in parsed.elements]
    assert bjt['cje'] == pytest.approx(12e-12)
    assert (bjt['tf'], bjt['vje'], mos['cgso'], mos['cbd']) == (2e-9, .9, 1e-6, 4e-12)

    def circuit():
        return [VoltageSourceAC('V', 'in', '0', .002, 10000, offset=.63),
                Resistor('R', 'in', 'base', 2400),
                VoltageSource('VC', 'col', '0', 4), BJT('Q1', 'col', 'base', '0', Cje=3e-9, Cjc=3e-10, Tf=2e-9)]

    dt = 2**-21
    options = dict(dt=dt, dt_max=dt, adaptive=False)
    solver = MNASolver()
    whole = solver.solve_transient(circuit(), 12 * dt, **options)
    first = solver.solve_transient(circuit(), 5 * dt, **options)
    resumed = solver.solve_transient(circuit(), 7 * dt, t_start=first['final_state']['t'],
                                      initial_state=first['final_state'], **options)
    assert whole['success'] and first['success'] and resumed['success']
    assert ('Q1', 'be') in first['final_state']['cap_states']
    np.testing.assert_allclose(resumed['voltages']['base'], whole['voltages']['base'][5:], atol=1e-10, rtol=1e-9)
