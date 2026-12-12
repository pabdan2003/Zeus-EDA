"""External benchmarks. Neither onsemi mounting is the SG13G2 register."""
import math

import pytest

from nodalab.engine.native_eda_jobs import run_eda_job

# AND8380/D, table 6. R (K/W), tau (s).
COMMON = [[.068, 1e-6], [.148, 1e-5], [.466, 1e-4], [.347, 2.3e-4],
          [8.42, .014], [9.92, .071], [6.4, .340]]


@pytest.mark.parametrize('theta,tail', [
    (69.7, [[4, 4.41], [7.9, 1.67], [32, 72.4]]),
    (186.3, [[15.4, .42], [64.3, 10.98], [80.9, 31.3]]),
])
def test_onsemi_thermal_reference(tmp_path, theta, tail):
    terms = COMMON + tail
    package = dict(source='https://www.onsemi.com/download/application-notes/pdf/and8380-d.pdf',
                   theta_ja_k_per_w=theta, foster=terms, max_error_k_per_w=.1)
    cfg = dict(step_s=1, ambient_k=300, probes=[], package=package,
               frames=[dict(steps=1000, loads_a={}, extra_power_w=.25),
                       dict(steps=100, loads_a={})])
    project = dict(supply_v=1, pads=['V'], loads_a={'X': 0}, transient=cfg,
                   segments=[dict(a='V', b='X', ohms=1)])
    trace = run_eda_job(project, 'power', tmp_path)['transient']['package']['junction_k']
    assert (trace[1000] - 300) * 4 == pytest.approx(theta, abs=.1)
    for t in [1, 10, 100, 1000, 1001, 1100]:
        expected = sum(r * (1 - math.exp(-min(t, 1000) / tau)) *
                       math.exp(-max(t - 1000, 0) / tau) for r, tau in terms)
        assert trace[t] == pytest.approx(300 + expected / 4, abs=1e-9)
    package['theta_ja_k_per_w'] = 80
    with pytest.raises(ValueError, match='Foster error'):
        run_eda_job(project, 'power', tmp_path)


def test_ihp_current_and_resistance_tables(tmp_path):
    # IHP process control 2.14 and 2.16. Use wide lines and test both sides of the knee.
    cases = [('Metal1', 1, 1, 3400), ('Metal1', .16, .36, 3400),
             ('TopMetal1', 2, 30, 3700), ('TopMetal2', 3, 48, 3800),
             ('Contact', None, .3, None), ('TopVia1', None, 1.4, None),
             ('TopVia2', None, 10, None)]
    for i in range(2, 6):
        cases.extend([(f'Metal{i}', 1, 2, 3500), (f'Metal{i}', .2, .6, 3500),
                      (f'Via{i-1}', None, .4, None)])
    segments = []
    loads = {}
    for index, (layer, width, limit, _) in enumerate(cases):
        geom = {'layer': layer}
        if width:
            geom['width_um'] = width
        node = str(index + 1)
        segments.append(dict(a='V', b=node, ohms=1, sg13g2=geom))
        loads[node] = 1.5 * limit / 1000
    cfg = dict(step_s=.1, ambient_k=378.15, probes=list(loads), sg13g2_tcr=True,
               frames=[dict(steps=1, loads_a=loads), dict(steps=1, loads_a={})])
    project = dict(supply_v=1, pads=['V'], loads_a={'1': 0}, segments=segments, transient=cfg)
    result = run_eda_job(project, 'power', tmp_path)['transient']
    for segment, (_, _, limit, ppm) in zip(result['segments'], cases, strict=True):
        data = segment['sg13g2']
        assert data['limit_a'] == pytest.approx(limit / 1000)
        assert data['exceeds_at_105_c'] and not data['mean_abs_exceeds_at_105_c']
        assert data['mean_abs_a'] == pytest.approx(limit * .00075)
        node = segment['b']
        assert result['probe_drop_v'][node][1] == pytest.approx(
            loads[node] * (1 + (ppm or 0) * 1e-6 * 78.15))
