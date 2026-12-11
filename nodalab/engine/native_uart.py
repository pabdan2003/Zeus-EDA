"""Decode UART frames from captured voltage and time samples."""
import ctypes as c
from functools import lru_cache

from nodalab.engine.native_fourier import Sample
from nodalab.engine.native_library import engine_symbol


class Frame(c.Structure):
    _fields_ = [('start', c.c_double), ('value', c.c_uint16), ('flags', c.c_uint16)]


@lru_cache(maxsize=1)
def _decoder():
    function = engine_symbol('nodalab_decode_uart_v1')
    function.argtypes = [c.POINTER(Sample), c.c_size_t, c.c_double, c.c_double,
                         c.c_uint8, c.c_uint8, c.c_uint8, c.c_bool, c.POINTER(Frame)]
    function.restype = c.c_ssize_t
    return function


def decode_uart(samples, baud, threshold, bits=8, parity='none', stop_bits=1, inverted=False):
    if bits not in range(5, 10) or stop_bits not in (1, 2) or parity not in ('none', 'even', 'odd'):
        raise ValueError('Invalid UART format.')
    data = (Sample * len(samples))(*(Sample(time, value) for time, value in samples))
    frames = (Frame * len(samples))()
    count = _decoder()(data, len(data), baud, threshold, bits,
                       ('none', 'even', 'odd').index(parity), stop_bits, inverted, frames)
    if count == -2:
        raise ValueError('The capture needs at least four samples per UART bit. Capture at a faster time step.')
    if count < 0:
        raise ValueError('UART decoding needs ordered, finite samples and a positive baud rate.')
    return [(frame.start, frame.value if not frame.flags & 4 else None, frame.flags)
            for frame in frames[:count]]
