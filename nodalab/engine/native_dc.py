"""Host callbacks for the Rust DC Newton loop."""
import ctypes as ct
from functools import lru_cache

import numpy as np

from .native_library import engine_symbol

_SIZE = ct.c_size_t
_ARRAY = ct.POINTER(ct.c_double)
_HOST = ct.CFUNCTYPE(ct.c_uint8, _ARRAY, _ARRAY)


@lru_cache(maxsize=1)
def load_dc_kernel():
    run = engine_symbol('nodalab_run_dc_v1')
    run.argtypes = [_SIZE, _SIZE, _SIZE, ct.c_double, _ARRAY, ct.POINTER(_SIZE), _HOST]
    run.restype = ct.c_uint8
    return run


def run_dc(x, nodes, limit, tol, solve):
    run = load_dc_kernel()
    iterations = _SIZE()
    error = None

    @_HOST
    def host(current, output):
        nonlocal error
        try:
            values = np.ctypeslib.as_array(current, (x.size,))
            result = solve(values)
            if result is None:
                return 1
            np.copyto(np.ctypeslib.as_array(output, (x.size,)), result)
            return 0
        except BaseException as exc:
            error = exc
            return 2

    status = run(x.size, nodes, max(0, limit), tol, x.ctypes.data_as(_ARRAY),
                 ct.byref(iterations), host)
    if status == 2:
        raise error
    return status, iterations.value


_RAMP_HOST = ct.CFUNCTYPE(ct.c_uint8, ct.c_double, _ARRAY, _ARRAY)


@lru_cache(maxsize=1)
def load_ramp_kernel():
    run = engine_symbol('nodalab_run_ramp_v1')
    run.argtypes = [_SIZE, _SIZE, _ARRAY, _RAMP_HOST]
    run.restype = ct.c_uint8
    return run


def run_ramp(x, steps, solve):
    run = load_ramp_kernel()
    error = None

    @_RAMP_HOST
    def host(alpha, current, output):
        nonlocal error
        try:
            values = np.ctypeslib.as_array(current, (x.size,))
            result = solve(alpha, values)
            if result is None:
                return 1
            np.copyto(np.ctypeslib.as_array(output, (x.size,)), result)
            return 0
        except BaseException as exc:
            error = exc
            return 2

    status = run(x.size, steps, x.ctypes.data_as(_ARRAY), host)
    if status == 2:
        raise error


_SWEEP_POINT = ct.CFUNCTYPE(ct.c_uint8, ct.c_double, _SIZE)


@lru_cache(maxsize=1)
def _sweep_kernel():
    sweep = engine_symbol('nodalab_run_dc_sweep_v1')
    sweep.argtypes = [ct.c_double, ct.c_double, _SIZE, _SWEEP_POINT]
    sweep.restype = ct.c_uint8
    return sweep


def source_sweep(solver, circuit, source, start, stop, count, observe, cancelled=lambda: False):
    """Sample an independent source without modifying the circuit or its device state."""
    from copy import copy
    from .components import CurrentSource, VoltageSource

    positions = [i for i, item in enumerate(circuit)
                 if item.name == source and isinstance(item, (CurrentSource, VoltageSource))]
    if len(positions) != 1:
        raise ValueError('Select a unique independent DC source.')
    if not 2 <= count <= 10_001:
        raise ValueError('Use a finite nonzero sweep range and 2–10001 points.')
    index = positions[0]
    field = 'V' if isinstance(circuit[index], VoltageSource) else 'I_val'
    rows = []
    error = None

    @_SWEEP_POINT
    def point(value, _):
        nonlocal error
        try:
            if cancelled():
                return 3
            devices = [copy(item) for item in circuit]
            setattr(devices[index], field, value)
            result = solver.solve_dc(devices, update_relay_state=False)
            if not result.get('success'):
                raise ValueError(f'{source} = {value:g}: {result.get("error", "DC solve failed")}')
            voltages = result['voltages']
            rows.append((value, voltages[observe]))
            return 0
        except BaseException as exc:
            error = exc
            return 2

    status = _sweep_kernel()(start, stop, count, point)
    if error is not None:
        raise error
    if status == 1:
        raise ValueError('Use a finite nonzero sweep range and 2–10001 points.')
    return rows, status == 3
