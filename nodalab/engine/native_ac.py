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


@lru_cache(maxsize=1)
def _noise_kernel():
    evaluate = engine_symbol('nodalab_noise_sample_v2')
    evaluate.argtypes = [ct.c_size_t, ct.c_void_p, ct.c_void_p, ct.c_void_p, ct.c_size_t,
                         ct.c_void_p, ct.c_void_p, ct.c_double, ct.c_size_t, ct.c_size_t, ct.c_size_t, ct.c_double,
                         ct.c_size_t, ct.c_size_t, ct.c_void_p]
    evaluate.restype = ct.c_bool
    return evaluate


def noise_sample(matrix, netlist, bias, omega, measurement, source, kelvin, source_resistor, load):
    transpose = np.ascontiguousarray(matrix.T, dtype=np.complex128)
    densities = np.empty(3, dtype=np.float64)
    if not _noise_kernel()(netlist.size, transpose.ctypes.data, netlist.commands.ctypes.data,
                           netlist.parameters.ctypes.data, len(netlist.commands), netlist.noise.ctypes.data,
                           bias.ctypes.data, omega,
                           *measurement, source, kelvin,
                           netlist.resistor_commands.get(source_resistor, len(netlist.commands)),
                           netlist.resistor_commands.get(load, len(netlist.commands)), densities.ctypes.data):
        raise ValueError('Could not solve noise for this circuit.')
    return densities


@lru_cache(maxsize=1)
def _noise_band_kernel():
    evaluate = engine_symbol('nodalab_noise_band_rms_v1')
    evaluate.argtypes = [ct.c_size_t, ct.c_void_p, ct.c_void_p]
    evaluate.restype = ct.c_double
    return evaluate


def noise_band_rms(frequencies, density):
    frequencies = np.ascontiguousarray(frequencies, dtype=np.float64)
    density = np.ascontiguousarray(density, dtype=np.float64)
    if frequencies.ndim != 1 or frequencies.shape != density.shape:
        raise ValueError('Noise band frequencies and density must have the same length.')
    return _noise_band_kernel()(len(frequencies), frequencies.ctypes.data, density.ctypes.data)



@lru_cache(maxsize=1)
def _mosfet_kernel():
    function = engine_symbol('nodalab_mosfet_point_v1')
    pointer = ct.POINTER(ct.c_double)
    function.argtypes = [pointer, ct.c_double, ct.c_double, pointer]
    function.restype = None
    return function


def mosfet_point(parameters, vgs, vds):
    output = (ct.c_double * 3)()
    _mosfet_kernel()((ct.c_double * 7)(*parameters), vgs, vds, output)
    return tuple(output)
