"""Decode synchronous serial bus captures in Rust."""
import ctypes as c
from functools import lru_cache
import json

from nodalab.engine.native_fourier import Sample
from nodalab.engine.native_library import engine_symbol


@lru_cache(maxsize=1)
def _decoder():
    function = engine_symbol('nodalab_serial_bus_v1')
    function.argtypes = [c.POINTER(Sample), c.c_size_t, c.POINTER(Sample), c.c_size_t,
                         c.c_double, c.c_uint8, c.c_uint8, c.c_uint8, c.c_bool,
                         c.c_void_p, c.c_size_t]
    function.restype = c.c_ssize_t
    return function


def decode_serial_bus(clock, data, threshold, protocol, *, mode=0, width=8, lsb_first=False):
    if protocol not in ('i2c', 'spi') or mode not in range(4) or width not in range(4, 33):
        raise ValueError('Invalid serial bus format.')
    clock = (Sample * len(clock))(*(Sample(*pair) for pair in clock))
    data = (Sample * len(data))(*(Sample(*pair) for pair in data))
    decode = _decoder()
    args = (clock, len(clock), data, len(data), threshold, int(protocol == 'spi'), mode, width, lsb_first)
    length = decode(*args, None, 0)
    if length == -2:
        raise ValueError('The clock and data captures must overlap in time.')
    if length < 0:
        raise ValueError('Decoding needs ordered, finite clock and data samples.')
    result = c.create_string_buffer(length)
    if decode(*args, result, length) != length:
        raise RuntimeError('Could not read the decoded bus.')
    return json.loads(result.raw)


class _SpiTrace(c.Structure):
    _fields_ = [('samples', c.POINTER(Sample)), ('count', c.c_size_t)]


@lru_cache(maxsize=1)
def _full_spi_decoder():
    function = engine_symbol('nodalab_spi_full_v1')
    function.argtypes = [c.POINTER(_SpiTrace), c.c_double, c.c_uint8, c.c_uint8,
                         c.c_bool, c.c_bool, c.c_void_p, c.c_size_t]
    function.restype = c.c_ssize_t
    return function


def decode_full_spi(clock, mosi, miso, chip_select, threshold, *, mode=0, width=8,
                    lsb_first=False, active_high=False):
    if mode not in range(4) or width not in range(4, 33):
        raise ValueError('Invalid SPI format.')
    traces = [(Sample * len(trace))(*(Sample(*pair) for pair in trace))
              for trace in (clock, mosi, miso, chip_select)]
    descriptors = (_SpiTrace * 4)(*(_SpiTrace(trace, len(trace)) for trace in traces))
    args = (descriptors, threshold, mode, width, lsb_first, active_high)
    decode = _full_spi_decoder()
    length = decode(*args, None, 0)
    if length == -2:
        raise ValueError('The four SPI signals must overlap in time.')
    if length <= 0:
        raise ValueError('SPI decoding needs ordered, finite samples on all four signals.')
    result = c.create_string_buffer(length)
    if decode(*args, result, length) != length:
        raise RuntimeError('Could not read the decoded bus.')
    return json.loads(result.raw)
