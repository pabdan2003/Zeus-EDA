"""Harmonic analysis of captured samples through the Rust engine."""
import ctypes as c
from functools import lru_cache
import math

from nodalab.engine.native_library import engine_symbol


class Sample(c.Structure):
    _fields_ = [('time', c.c_double), ('value', c.c_double)]


class Harmonic(c.Structure):
    _fields_ = [('rms', c.c_double), ('phase_deg', c.c_double)]


@lru_cache(maxsize=1)
def _kernel():
    function = engine_symbol('nodalab_fourier_v1')
    function.argtypes = [c.POINTER(Sample), c.c_size_t, c.c_double, c.POINTER(Harmonic),
                         c.c_size_t, c.POINTER(c.c_double), c.POINTER(c.c_double)]
    function.restype = c.c_int
    return function


def analyze_fourier(samples, frequency, harmonics):
    if not 1 <= harmonics <= 64:
        raise ValueError('Choose between 1 and 64 harmonics')
    samples = (Sample * len(samples))(*(Sample(t, value) for t, value in samples))
    coefficients = (Harmonic * harmonics)()
    dc = c.c_double()
    thd = c.c_double()
    error = _kernel()(samples, len(samples), frequency, coefficients,
                      harmonics, c.byref(dc), c.byref(thd))
    if error:
        raise ValueError({
            1: 'Fourier analysis needs finite samples with increasing timestamps.',
            2: 'The capture needs at least one full period at the selected frequency.',
            3: 'The capture is too sparse for the requested harmonics. Reduce the harmonic count or capture at a faster time step.',
        }[error])
    return dc.value, [(h.rms, h.phase_deg) for h in coefficients], (
        thd.value if math.isfinite(thd.value) else None)
