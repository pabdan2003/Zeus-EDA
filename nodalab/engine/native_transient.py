"""Host callbacks for the Rust analog time integrator."""
import ctypes as ct
from functools import lru_cache
import time

import numpy as np

from .native_library import engine_symbol

_SIZE = ct.c_size_t
_FLOAT = ct.c_double
_ARRAY = ct.POINTER(_FLOAT)
_EVENT = ct.c_uint8
_HOST = ct.CFUNCTYPE(_EVENT, _EVENT, _FLOAT, _FLOAT, _ARRAY, _ARRAY)
_START, _NEWTON, _ESTIMATE, _ACCEPT = range(4)
_COMPLETE, _PAUSED, _SINGULAR, _NO_CONVERGENCE, _HOST_ERROR = range(5)


class _Config(ct.Structure):
    _fields_ = [
        ('size', _SIZE), ('nodes', _SIZE), ('max_steps', _SIZE), ('max_nr', _SIZE),
        ('duration', _FLOAT), ('dt_min', _FLOAT), ('dt_max', _FLOAT),
        ('tol_abs', _FLOAT), ('tol_rel', _FLOAT), ('nr_tol', _FLOAT),
        ('budget', _FLOAT), ('nonlinear', ct.c_bool), ('estimate_lte', ct.c_bool),
    ]


class _Cursor(ct.Structure):
    _fields_ = [
        ('time', _FLOAT), ('dt', _FLOAT), ('last_error', _FLOAT),
        ('nr_done', _SIZE), ('phase', _EVENT),
    ]


@lru_cache(maxsize=1)
def load_transient_kernel():
    run = engine_symbol('nodalab_run_transient_v1')
    run.argtypes = [ct.POINTER(_Config), ct.POINTER(_Cursor), _ARRAY, _ARRAY, _HOST]
    run.restype = _EVENT
    return run


def run_transient(x, *, start, duration, dt, dt_min, dt_max, nodes,
                  max_steps, deadline, nonlinear, max_nr, nr_tol,
                  estimate_lte, tol_abs, tol_rel, prepare, solve, accept,
                  pending):
    """Execute the time loop, returning an error and any suspended Newton state."""
    if nonlinear and max_nr < 1:
        raise ValueError('Newton-Raphson requires at least one iteration')
    run = load_transient_kernel()

    size = x.size
    limit = _SIZE(-1).value if max_steps is None else max(0, max_steps)
    config = _Config(size, nodes, limit, max(1, max_nr), duration, dt_min, dt_max,
                     tol_abs, tol_rel, nr_tol, float('inf'), nonlinear, estimate_lte)
    cursor = _Cursor(start, dt, float('nan'), 0, _START)
    iterate = x.copy()
    if (pending and pending['time'] == start
            and pending['phase'] in (_START, _NEWTON, _ESTIMATE)
            and pending['estimate_lte'] == estimate_lte
            and pending['dt'] >= dt_min
            and np.shape(pending['trial']) == x.shape):
        # Continue the same tentative step, including the Newton iterate.
        np.copyto(iterate, pending['trial'])
        cursor.dt = pending['dt']
        cursor.last_error = pending['last_error']
        cursor.nr_done = pending['nr_done']
        cursor.phase = pending['phase']
    error = None

    @_HOST
    def host(event, t, step_dt, current, output):
        nonlocal error
        try:
            values = np.ctypeslib.as_array(current, (size,))
            if event == _START:
                prepare(values)
            elif event == _ACCEPT:
                accept(t, step_dt, values)
            else:
                integration = 'backward_euler' if event == _ESTIMATE else 'trapezoidal'
                result = solve(t, step_dt, values, integration)
                if result is None:
                    return 1
                np.copyto(np.ctypeslib.as_array(output, (size,)), result)
            return 0
        except BaseException as exc:
            # Exceptions may not unwind through the C ABI.
            error = exc
            return 2

    if deadline is not None:
        config.budget = max(0.0, deadline - time.perf_counter())
    status = run(ct.byref(config), ct.byref(cursor), x.ctypes.data_as(_ARRAY),
                 iterate.ctypes.data_as(_ARRAY), host)
    if status == _HOST_ERROR:
        raise error
    if status == _SINGULAR:
        return 'Singular system', None
    if status == _NO_CONVERGENCE:
        return f'NR did not converge in {max_nr} iterations (err={cursor.last_error:.2e})', None
    if status == _PAUSED:
        return None, {
            'time': cursor.time, 'dt': cursor.dt,
            'last_error': cursor.last_error, 'nr_done': cursor.nr_done,
            'phase': cursor.phase, 'trial': iterate, 'estimate_lte': estimate_lte,
        }
    return None, None
