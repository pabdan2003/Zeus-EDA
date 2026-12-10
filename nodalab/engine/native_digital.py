"""C ABI for the Rust event simulator."""
import ctypes as ct
from functools import lru_cache
from types import SimpleNamespace

from .native_library import engine_symbol

HANDLE = ct.c_void_p
U32 = ct.c_uint32
BYTE = ct.c_uint8
SIZE = ct.c_size_t
TIME = ct.c_double
MISSING = (1 << 32) - 1
CLOCK = MISSING - 1
UNSET = 2


class EventRecord(ct.Structure):
    _fields_ = [('time', TIME), ('net', U32), ('source', U32), ('value', BYTE)]


class Sample(ct.Structure):
    _fields_ = [('time', TIME), ('value', BYTE)]


@lru_cache(maxsize=1)
def digital_api():
    apis = {
        'new': (HANDLE, ()),
        'free': (None, (HANDLE,)),
        'add': (U32, (HANDLE, U32, U32, TIME, ct.POINTER(U32), SIZE,
                      ct.POINTER(U32), SIZE, ct.POINTER(U32), SIZE, ct.POINTER(BYTE), SIZE)),
        'schedule': (None, (HANDLE, U32, TIME, BYTE)),
        'clock': (None, (HANDLE, U32, TIME, TIME, TIME)),
        'settle': (ct.c_bool, (HANDLE, ct.POINTER(U32), ct.POINTER(BYTE), SIZE, SIZE)),
        'run': (SIZE, (HANDLE, TIME, ct.c_bool)),
        'events': (ct.POINTER(EventRecord), (HANDLE,)),
        'release_events': (None, (HANDLE,)),
        'trace': (ct.POINTER(Sample), (HANDLE, U32, ct.POINTER(SIZE))),
        'seen': (ct.POINTER(U32), (HANDLE, ct.POINTER(SIZE))),
        'level': (BYTE, (HANDLE, U32)),
        'at': (BYTE, (HANDLE, U32, TIME)),
        'count': (SIZE, (HANDLE,)),
        'latch': (BYTE, (HANDLE, U32)),
        'counter': (ct.POINTER(BYTE), (HANDLE, U32, ct.POINTER(SIZE))),
        'reset': (None, (HANDLE, ct.c_bool)),
    }
    bound = SimpleNamespace()
    for name, (result, args) in apis.items():
        function = engine_symbol(f'nodalab_digital_{name}_v1')
        function.restype = result
        function.argtypes = args
        setattr(bound, name, function)
    return bound
