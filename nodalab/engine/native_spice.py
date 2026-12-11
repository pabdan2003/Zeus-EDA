"""A per-deck context for Rust SPICE parameter expressions."""
import ctypes as c
import json
from functools import lru_cache

from nodalab.engine.native_library import engine_symbol


@lru_cache(maxsize=1)
def _api():
    new = engine_symbol('nodalab_spice_params_new_v1')
    new.argtypes, new.restype = [], c.c_void_p
    define = engine_symbol('nodalab_spice_params_define_v1')
    define.argtypes = [c.c_void_p, c.c_char_p, c.c_size_t, c.c_char_p, c.c_size_t]
    define.restype = c.c_bool
    evaluate = engine_symbol('nodalab_spice_params_evaluate_v1')
    evaluate.argtypes = [c.c_void_p, c.c_char_p, c.c_size_t, c.POINTER(c.c_double)]
    evaluate.restype = c.c_int
    free = engine_symbol('nodalab_spice_params_free_v1')
    free.argtypes, free.restype = [c.c_void_p], None
    diode = engine_symbol('nodalab_spice_diode_model_v1')
    diode.argtypes = [c.c_void_p, c.c_char_p, c.c_size_t, c.POINTER(c.c_double)]
    diode.restype = c.c_int
    return new, define, evaluate, free, diode


@lru_cache(maxsize=1)
def _import_api():
    load = engine_symbol('nodalab_spice_import_v1')
    load.argtypes = c.c_char_p, c.c_size_t, c.POINTER(c.c_size_t)
    load.restype = c.c_void_p
    free = engine_symbol('nodalab_spice_import_free_v1')
    free.argtypes, free.restype = [c.c_void_p, c.c_size_t], None
    return load, free


def import_deck(text, source):
    data = json.dumps({'text': text, 'source': source}, ensure_ascii=False).encode()
    load, free = _import_api()
    size = c.c_size_t()
    result = load(data, len(data), c.byref(size))
    if not result:
        raise RuntimeError('Could not read the SPICE netlist.')
    try:
        deck = json.loads(c.string_at(result, size.value))
    finally:
        free(result, size.value)
    if deck['error']:
        raise ValueError(deck['error'])
    return deck


class SpiceParameters:
    def __enter__(self):
        self._new, self._define, self._evaluate, self._free, self._diode = _api()
        self._handle = self._new()
        return self

    def __exit__(self, *_):
        self._free(self._handle)
        self._handle = None

    def define(self, name, expression):
        key = name.encode('utf-8')
        source = expression.strip().strip("'").encode('utf-8')
        if not self._define(self._handle, key, len(key), source, len(source)):
            raise ValueError(f'invalid SPICE parameter: {name}')

    def evaluate(self, expression):
        data = expression.strip().strip("'").encode('utf-8')
        result = c.c_double()
        error = self._evaluate(self._handle, data, len(data), c.byref(result))
        if error:
            reason = {1: 'invalid expression', 2: 'undefined parameter',
                      3: 'cyclic or deeply nested expression', 4: 'non-finite result'}[error]
            raise ValueError(f'{reason}: {expression}')
        return result.value

    def diode_model(self, saturation, ideality, series):
        data = json.dumps((saturation, ideality, series)).encode()
        result = (c.c_double * 3)()
        code = self._diode(self._handle, data, len(data), result)
        if code:
            raise ValueError({
                1: 'invalid diode model expression', 2: 'undefined diode model parameter',
                3: 'cyclic or deeply nested diode model expression', 4: 'non-finite diode model',
                5: 'diode IS and N must be positive and RS nonnegative',
            }[code])
        return tuple(result)
