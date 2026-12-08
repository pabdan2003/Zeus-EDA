"""Locate and load the Rust library shipped with Zeus."""
import ctypes
from functools import lru_cache
from pathlib import Path
import sys


@lru_cache(maxsize=1)
def load_engine_library():
    names = {'darwin': 'libzeus_engine.dylib', 'win32': 'zeus_engine.dll',
             'linux': 'libzeus_engine.so'}
    name = names.get(sys.platform)
    if name is None:
        raise RuntimeError(f'Zeus has no Rust simulation library for {sys.platform}')
    path = Path(__file__).resolve().with_name(name)
    try:
        return ctypes.CDLL(str(path))
    except OSError as error:
        raise RuntimeError(
            'Cannot load the Rust simulation engine. From a source checkout, '
            'run python scripts/build_native.py.'
        ) from error


def engine_symbol(name):
    try:
        return getattr(load_engine_library(), name)
    except AttributeError as error:
        raise RuntimeError('The Rust simulation engine is out of date. '
                           'Rebuild it with python scripts/build_native.py.') from error
