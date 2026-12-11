"""Validate firmware clock advances against the Rust cycle counter contract."""
import ctypes as c
from functools import lru_cache

from .native_library import engine_symbol


@lru_cache(maxsize=1)
def _clock():
    advance = engine_symbol('nodalab_firmware_clock_v1')
    advance.argtypes = [c.c_uint32, c.c_uint64, c.c_uint64, c.POINTER(c.c_double)]
    advance.restype = c.c_bool
    return advance


def cycle_time(hz, before, after):
    output = (c.c_double * 2)()
    if not (0 < hz < 2**32 and 0 <= before <= 2**53 and 0 <= after <= 2**53
            and _clock()(hz, before, after, output)):
        raise ValueError('Invalid AVR clock advance.')
    return tuple(output)


@lru_cache(maxsize=1)
def _picoseconds():
    convert = engine_symbol('nodalab_firmware_picoseconds_v1')
    convert.argtypes = [c.c_uint32, c.c_uint64]
    convert.restype = c.c_uint64
    return convert


def cycle_picoseconds(hz, cycles):
    result = _picoseconds()(hz, cycles)
    if not result:
        raise ValueError('Firmware timestamp exceeds the RTL time grid.')
    return result
