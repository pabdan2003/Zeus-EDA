import math

import pytest

from nodalab.engine.native_fourier import analyze_fourier


def test_fourier_analyzes_adaptive_samples_and_uses_complete_periods():
    signal = []
    for index in range(1901):
        time = index / 100000 + (0.000002 if index % 3 else 0.0)
        angle = math.tau * 500 * time
        signal.append((time, 3 + 2 * math.cos(angle) + .4 * math.sin(3 * angle)))
    dc, spectrum, thd = analyze_fourier(signal, 500, 5)
    assert dc == pytest.approx(3, abs=.0001)
    assert spectrum[0][0] == pytest.approx(math.sqrt(2), rel=.0002)
    assert spectrum[2][0] == pytest.approx(.4 / math.sqrt(2), rel=.001)
    assert spectrum[1][0] < 1e-4
    assert thd == pytest.approx(.2, rel=.001)


def test_fourier_rejects_short_and_sparse_records_and_handles_pure_dc():
    samples = [(n / 100000, 1.5) for n in range(1001)]
    dc, harmonics, thd = analyze_fourier(samples, 100, 5)
    assert dc == pytest.approx(1.5)
    assert harmonics[0][0] < 1e-12
    assert thd is None
    with pytest.raises(ValueError, match='full period'):
        analyze_fourier(samples[:40], 100, 5)
    with pytest.raises(ValueError, match='too sparse'):
        analyze_fourier(samples[::100], 100, 5)
