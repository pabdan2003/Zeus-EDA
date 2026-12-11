import numpy as np
import pytest

from nodalab.engine import BJT, Capacitor, Inductor, MNASolver, MOSFET, OpAmp, Resistor, VoltageSource, VoltageSourceAC


def test_rc_noise_matches_johnson_spectrum_and_gain():
    resistance, capacitance, temperature = 2300, 48e-9, 305
    circuit = [VoltageSourceAC('V1', 'in', '0', 1, 1000),
               Resistor('R1', 'in', 'out', resistance), Capacitor('C1', 'out', '0', capacitance)]
    frequencies = np.array([10, 100, 1000, 10_000])
    spectrum = MNASolver().thermal_noise(circuit, frequencies, 'out', '0', 'V1', temperature)
    johnson = np.sqrt(4 * 1.380649e-23 * temperature * resistance)
    gain = 1 / np.sqrt(1 + (2 * np.pi * frequencies * resistance * capacitance) ** 2)
    np.testing.assert_allclose(spectrum['output'], johnson * gain, rtol=1e-9, atol=0)
    np.testing.assert_allclose(spectrum['input'], johnson, rtol=1e-9, atol=0)


def test_differential_noise_adds_powers_and_reports_undefined_input_reference():
    circuit = [VoltageSourceAC('V1', 'in', '0', 1, 1000),
               Resistor('R1', 'in', 'left', 1000), Resistor('R2', 'in', 'right', 2000)]
    noise = MNASolver().thermal_noise(circuit, [60], 'left', 'right', 'V1', 300)
    np.testing.assert_allclose(noise['output'], [np.sqrt(4 * 1.380649e-23 * 300 * 3000)], atol=0)
    assert np.isnan(noise['input'][0])
    with pytest.raises(ValueError, match='supports linear RLC'):
        MNASolver().thermal_noise([*circuit, OpAmp('U1', 'left', 'right', 'in')], [60], 'left', 'right', 'V1', 300)


def test_bode_dialog_plots_and_exports_both_noise_references(tmp_path, monkeypatch):
    from PyQt6.QtCore import QPointF
    from PyQt6.QtWidgets import QFileDialog

    from main import MainWindow
    from nodalab.ui.dialogs.bode_dialog import BodeDialog
    from nodalab.ui.style import COLORS
    from tests.test_pcb_fabrication import _APP

    window = MainWindow()
    window._clear_circuit()
    window.scene.place_component('VAC', QPointF(25, 0), name='V1', node1='in', node2='0')
    window.scene.place_component('R', QPointF(125, 0), name='R1', value=1000, node1='in', node2='out')
    window.scene.place_component('C', QPointF(225, 0), name='C1', value=100e-9, node1='out', node2='0')
    dialog = BodeDialog(window.scene, COLORS, window)
    try:
        dialog.sp_points.setValue(10)
        dialog.cb_out.setCurrentText('out')
        dialog.chk_noise.setChecked(True)
        dialog._run_sweep()
        assert len(dialog.ax_noise.lines) == 2
        path = tmp_path / 'bode.csv'
        monkeypatch.setattr(QFileDialog, 'getSaveFileName', lambda *args: (str(path), ''))
        dialog._export_csv()
        assert path.read_text().splitlines()[0].endswith('output_noise_v_sqrt_hz,input_noise_v_sqrt_hz')
        assert len(path.read_text().splitlines()) == 11
    finally:
        dialog.close()
        window.close()


def test_biased_mos_noise_and_input_reference_use_the_adjoint_transfer():
    kelvin = 300
    kp, threshold, gate, load = 1e-3, 0.8, 1.3, 4000
    circuit = [VoltageSource('VCC', 'rail', '0', 3, ac_voltage=0),
               Inductor('L1', 'rail', 'supply', 10e-6),
               VoltageSourceAC('VIN', 'gate', '0', 1, 100, offset=gate),
               MOSFET('M1', 'out', 'gate', '0', Vth=threshold, Kn=kp),
               Resistor('R1', 'supply', 'out', load)]
    polar = MNASolver().solve_dc(circuit)
    assert polar['success'] and 'warning' not in polar
    assert polar['voltages']['out'] == pytest.approx(3 - 0.5 * kp * (gate - threshold) ** 2 * load, abs=15e-6)
    frequencies = np.array([10., 1e3, 1e6])
    spectrum = MNASolver().thermal_noise(circuit, frequencies, 'out', '0', 'VIN', kelvin)
    gm = kp * (gate - threshold)
    z = np.abs(load + 2j * np.pi * frequencies * 10e-6)
    expected = np.sqrt(4 * 1.380649e-23 * kelvin * (load + (2 / 3) * gm * z**2))
    np.testing.assert_allclose(spectrum['output'], expected, rtol=1e-8, atol=0)
    np.testing.assert_allclose(spectrum['input'], expected / (gm * z), rtol=1e-8, atol=0)
    result = MNASolver().solve_ac_single(circuit, 100)
    assert result['success']
    assert result['voltages']['out'] == pytest.approx(-gm * (load + 2j * np.pi * 100 * 10e-6))


def test_bjt_collector_shot_noise_is_referred_through_the_actual_gain():
    kelvin, vt, base, load, isat = 298, .02585, .67, 1500, 1e-15
    circuit = [VoltageSource('VCC', 'rail', '0', 5),
               VoltageSourceAC('VIN', 'base', '0', 1, 100, offset=base),
               Resistor('R1', 'rail', 'out', load),
               BJT('Q1', 'out', 'base', '0', Is=isat, Bf=150, Vt=vt)]
    collector = isat * np.exp(base / vt)
    gm = collector / vt
    spectrum = MNASolver().thermal_noise(circuit, [100], 'out', '0', 'VIN', kelvin)
    output = np.sqrt(4 * 1.380649e-23 * kelvin * load + 2 * 1.602176634e-19 * collector * load**2)
    np.testing.assert_allclose(spectrum['output'], [output], rtol=1e-8, atol=0)
    np.testing.assert_allclose(spectrum['input'], [output / (gm * load)], rtol=1e-8, atol=0)


def test_mosfet_flicker_adds_inverse_frequency_noise_and_band_integration_is_in_rms():
    from nodalab.engine.native_ac import noise_band_rms

    frequencies = [10, 1000, 100_000]
    p = 2e-14
    assert noise_band_rms(frequencies, np.sqrt(p / np.array(frequencies))) == pytest.approx(
        np.sqrt(p * np.log(frequencies[-1] / frequencies[0])), rel=1e-13)
    assert noise_band_rms(frequencies, [2e-9] * 3) == pytest.approx(2e-9 * np.sqrt(100_000 - 10))
    transistor = MOSFET('M1', 'out', 'gate', '0', Vth=0.8, Kn=.001, Kf=0)
    circuit = [VoltageSource('VCC', 'rail', '0', 3),
               VoltageSourceAC('VIN', 'gate', '0', 1, 100, offset=1.3),
               Resistor('R1', 'rail', 'out', 4000), transistor]
    solver = MNASolver()
    white = solver.thermal_noise(circuit, frequencies, 'out', '0', 'VIN', 300)
    transistor.Kf = 1e-27
    total = solver.thermal_noise(circuit, frequencies, 'out', '0', 'VIN', 300)
    added = total['output']**2 - white['output']**2
    expected = (4000**2 * transistor.Kf * .000125
                / (np.array(frequencies) * transistor.length**2 * 3.9 * 8.8541878128e-12 / transistor.tox))
    np.testing.assert_allclose(added, expected, rtol=1e-7, atol=0)


@pytest.mark.parametrize('polarity, family', [(1, 'NMOS'), (-1, 'PMOS')])
def test_complementary_mosfet_small_signal_stamps_match_the_iv_derivative(polarity, family):
    def circuit(gate):
        return [VoltageSource('VDD', 'rail', '0', polarity * 4.0, ac_voltage=0),
                VoltageSourceAC('VIN', 'gate', '0', 1.0, 100, offset=gate),
                Resistor('RD', 'rail', 'out', 2000),
                MOSFET('M', 'out', 'gate', '0', type_=family, Vth=polarity * .7, Kn=.002, lam=.025)]

    solver = MNASolver()
    bias = polarity * 1.2
    especially_small = 1e-5
    low = solver.solve_dc(circuit(bias - especially_small))
    high = solver.solve_dc(circuit(bias + especially_small))
    assert 'warning' not in low and 'warning' not in high
    gain = (high['voltages']['out'] - low['voltages']['out']) / (2 * especially_small)
    ac = solver.solve_ac_single(circuit(bias), 100)
    assert ac['success'] and ac['voltages']['out'] == pytest.approx(gain, rel=1e-5)


def test_noise_figure_uses_a_290k_source_and_can_exclude_load_noise():
    circuit = [VoltageSourceAC('VIN', 'input', '0', 1, 100),
               Resistor('RS', 'input', 'mid', 1000),
               Resistor('RD', 'mid', 'out', 1000),
               Resistor('RL', 'out', '0', 2000)]
    solver = MNASolver()
    results = solver.thermal_noise(circuit, [100, 200], 'out', '0', 'VIN', 290,
                                   source_resistor='RS', noiseless_load='RL')
    np.testing.assert_allclose(results['noise_figure_db'], [10 * np.log10(2)] * 2)
    loaded = solver.thermal_noise(circuit, [100], 'out', '0', 'VIN', 290, source_resistor='RS')
    assert loaded['noise_figure_db'][0] > results['noise_figure_db'][0]
    with pytest.raises(ValueError, match='source resistor'):
        solver.thermal_noise(circuit, [100], 'out', '0', 'VIN', 290, source_resistor='RD')
