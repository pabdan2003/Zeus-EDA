import json
import math
from pathlib import Path

import pytest

from nodalab.engine.native_eda_jobs import job_passed, run_eda_job


@pytest.fixture
def project():
    path = Path(__file__).resolve().parents[1] / 'examples/asic/power-calibration.json'
    return json.loads(path.read_text())


def test_coupling_and_stress_fit(project, tmp_path):
    result = run_eda_job(project, 'power', tmp_path)
    assert job_passed(result)
    trace = result['transient']
    pkg = trace['package']
    assert pkg['fit']['tau_s'] == pytest.approx(2)
    assert pkg['fit']['capacitance_j_per_k'] == pytest.approx(.05)
    # Closed-form common pole with temperature-dependent Joule feedback.
    q = .0003**2 * 10
    k = 1 - 40 * q * .0034
    rise = 40 * (.5 + q * (1 + .0034 * 65)) / k * (1 - math.exp(-k))
    assert pkg['junction_k'][200] == pytest.approx(365 + rise, abs=1e-7)
    assert pkg['junction_k'][-1] == pytest.approx(365 + rise / math.e, abs=1e-7)
    wire, idle = trace['segments']
    assert idle['thermal']['peak_k'] == pytest.approx(365 + rise)
    assert idle['sg13g2']['final_ohms'] == pytest.approx(5 * (1 + .0038 * (65 + rise / math.e)))
    assert trace['probe_drop_v']['X'][200] == pytest.approx(
        .003 * (1 + .0034 * (pkg['junction_k'][199] - 300)))
    em = wire['electromigration']
    assert em['fit']['activation_ev'] == pytest.approx(.72)
    assert em['fit']['current_exponent'] == pytest.approx(1.8)
    assert em['fit']['reference_life_hours'] == pytest.approx(100000)
    project['transient']['frames'][0]['extra_power_w'] = .65
    hot = run_eda_job(project, 'power', tmp_path)
    assert not job_passed(hot)
    assert hot['transient']['segments'][0]['electromigration'][
        'estimated_life_hours_if_waveform_repeats'] < em['estimated_life_hours_if_waveform_repeats']


@pytest.mark.parametrize('case,pattern', [
    ('package', 'Package fit error'), ('em', 'Stress fit error'),
    ('rank', 'independently'), ('reuse', 'Reused'), ('tcr', 'outside SG13G2 TCR'),
])
def test_invalid_calibration(project, tmp_path, case, pattern):
    cfg = project['transient']
    stress = project['segments'][0]['sg13g2_stress']
    if case == 'package':
        cfg['package']['check'][0][1] = 10
    elif case == 'em':
        stress['check'][0][2] *= 3
    elif case == 'rank':
        for row in stress['fit']:
            row[0] = 380
    elif case == 'reuse':
        stress['check'] = stress['fit'][:1]
    else:
        cfg['ambient_k'] = 395
    with pytest.raises(ValueError, match=pattern):
        run_eda_job(project, 'power', tmp_path)


def test_per_cut_and_qualification_are_independent(project, tmp_path):
    wire = project['segments'][0]
    wire['sg13g2'] = {'layer': 'Via1'}
    cfg = project['transient']
    cfg.pop('package')
    cfg['ambient_k'] = 378.15
    cfg['frames'] = [{'steps': 1, 'loads_a': {'X': .00036}}]
    result = run_eda_job(project, 'power', tmp_path)
    via = result['transient']['segments'][0]
    assert via['sg13g2']['limit_a'] == pytest.approx(.0004)
    assert via['electromigration']['estimated_life_hours_if_waveform_repeats'] == pytest.approx(1e5)
    assert via['sg13g2']['tcr_per_k'] is None
