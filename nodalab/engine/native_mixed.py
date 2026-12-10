"""Bindings for mixed-signal bridges and the native co-simulation timeline."""

import ctypes as ct
from functools import lru_cache
from types import SimpleNamespace

import numpy as np

from .native_digital import MISSING
from .native_library import engine_symbol

F64 = ct.c_double
I64 = ct.c_int64
U8 = ct.c_uint8
U32 = ct.c_uint32
SIZE = ct.c_size_t
PTR = ct.c_void_p
STEP = ct.CFUNCTYPE(ct.c_bool, SIZE, F64, F64)
ENCODING = {'gray': 1, 'twos_complement': 2}


class AdcConfig(ct.Structure):
    _fields_ = [('reference', F64), ('lsb', F64), ('offset', F64),
                ('bits', U32), ('encoding', U8)]


class AdcSample(ct.Structure):
    _fields_ = [('code', I64), ('encoded', ct.c_uint64)]


class DacSample(ct.Structure):
    _fields_ = [('converted', ct.c_bool), ('voltage', F64)]


@lru_cache(maxsize=1)
def mixed_api():
    contracts = {
        'digital_inputs': (None, (PTR, PTR, SIZE, PTR, SIZE, PTR)),
        'quantize': (I64, (ct.POINTER(AdcConfig), F64)),
        'adc': (None, (ct.POINTER(AdcConfig), PTR, PTR, PTR, ct.POINTER(I64), PTR, SIZE)),
        'dac': (None, (U32, U8, F64, PTR, PTR, ct.POINTER(I64), PTR, SIZE)),
        'compare': (None, (F64, F64, PTR, PTR, ct.POINTER(U8), PTR, SIZE)),
        'pwm_new': (PTR, ()),
        'pwm_free': (None, (PTR,)),
        'pwm': (F64, (PTR, F64, F64, PTR, PTR, PTR, SIZE)),
        'hold': (None, (F64, I64, F64, ct.POINTER(I64), ct.POINTER(F64), ct.POINTER(F64))),
        'run': (ct.c_bool, (F64, F64, STEP)),
    }
    api = SimpleNamespace()
    for name, (result, arguments) in contracts.items():
        function = engine_symbol(f'nodalab_mixed_{name}_v1')
        function.restype = result
        function.argtypes = arguments
        setattr(api, name, function)
    return api


def voltage_series(voltages, node):
    values = None if node == '0' else voltages.get(node)
    if values is None:
        return None
    return np.ascontiguousarray(values, dtype=np.float64).ctypes.data_as(ct.POINTER(F64))


def digital_inputs(digital, nets, times):
    """Read only the pins of a bridge, packed LSB first in native code."""
    if len(nets) > 63:
        raise ValueError('Mixed bridge inputs support up to 63 digital pins')
    values = (I64 * len(times))()
    with digital._lock:
        ids = (U32 * len(nets))(*(digital._ids.get(net, MISSING) for net in nets))
        mixed_api().digital_inputs(
            digital._handle, ids, len(nets), times.ctypes.data, len(times), values)
    return values


def run_windows(stop, width, step):
    error = None

    @STEP
    def callback(index, start, end):
        nonlocal error
        try:
            return step(index, start, end)
        except BaseException as caught:
            error = caught
            return False

    progressed = mixed_api().run(stop, width, callback)
    if error is not None:
        raise error
    if not progressed:
        raise ValueError('Mixed simulation window must advance the timeline')
