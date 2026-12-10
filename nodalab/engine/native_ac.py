"""AC matrix assembly for the supported linear RLC and source models."""
import ctypes as ct
from functools import lru_cache

import numpy as np

from .native_library import engine_symbol


_SWEEP_HOST = ct.CFUNCTYPE(ct.c_bool, ct.c_double, ct.POINTER(ct.c_double))


@lru_cache(maxsize=1)
def load_sweep_kernel():
    sweep = engine_symbol('nodalab_run_ac_sweep_v1')
    sweep.argtypes = [ct.c_size_t, ct.c_size_t, ct.c_void_p, ct.c_void_p, _SWEEP_HOST]
    sweep.restype = ct.c_bool
    return sweep


def run_ac_sweep(frequencies, width, solve):
    sweep = load_sweep_kernel()
    if width == 0:
        return np.empty((len(frequencies), 0), dtype=np.complex128)
    frequencies = np.ascontiguousarray(frequencies, dtype=float)
    samples = np.empty((len(frequencies), width), dtype=np.complex128)
    error = None

    @_SWEEP_HOST
    def host(omega, output):
        nonlocal error
        try:
            result = solve(omega)
            row = np.ctypeslib.as_array(output, (2 * width,)).view(np.complex128)
            np.copyto(row, result)
            return True
        except BaseException as exc:
            error = exc
            return False

    if not sweep(len(frequencies), width, frequencies.ctypes.data, samples.ctypes.data, host):
        raise error
    return samples
