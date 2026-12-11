"""Read VCD traces and GDSII hierarchy through Rust."""
import ctypes as c
from functools import lru_cache
import json

from .native_library import engine_symbol


@lru_cache(maxsize=1)
def _reader():
    function = engine_symbol('nodalab_inspect_exchange_v1')
    function.argtypes = [c.c_uint8, c.c_char_p, c.c_size_t, c.c_void_p, c.c_size_t]
    function.restype = c.c_ssize_t
    return function


def inspect_exchange(content, kind):
    if kind not in ('vcd', 'gds'):
        raise ValueError('Unknown EDA file format.')
    if len(content) > 64 * 1024 * 1024:
        raise ValueError('The inspector accepts files up to 64 MiB.')
    args = (int(kind == 'gds'), content, len(content))
    inspect = _reader()
    size = inspect(*args, None, 0)
    if size <= 0:
        raise ValueError('Could not read the EDA file.')
    buffer = c.create_string_buffer(size)
    if inspect(*args, buffer, size) != size:
        raise RuntimeError('Could not read the EDA report.')
    result = json.loads(buffer.raw)
    if 'error' in result:
        raise ValueError(result['error'])
    return result['data']
