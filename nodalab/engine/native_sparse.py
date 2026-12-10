"""Bindings for the Rust sparse LU backend."""
import ctypes as ct
from functools import lru_cache
from weakref import finalize

import numpy as np

from .native_library import engine_symbol

_POINTER = ct.c_void_p
_SIZE = ct.c_size_t


@lru_cache(maxsize=None)
def _kernel(symbol, arguments, result):
    function = engine_symbol(symbol)
    function.argtypes = arguments
    function.restype = result
    return function


def _solve_real(matrix, rhs, symbol):
    if (not isinstance(matrix, np.ndarray) or matrix.ndim != 2
            or matrix.shape[0] != matrix.shape[1] or np.shape(rhs) != (matrix.shape[0],)
            or np.iscomplexobj(matrix) or np.iscomplexobj(rhs)):
        return None
    solve = _kernel(symbol, (_SIZE, _POINTER, _POINTER, _POINTER),
                    ct.c_bool)
    matrix = np.ascontiguousarray(matrix, dtype=np.float64)
    rhs = np.ascontiguousarray(rhs, dtype=np.float64)
    result = np.empty_like(rhs)
    if solve(len(rhs), matrix.ctypes.data, rhs.ctypes.data, result.ctypes.data):
        return result
    return None


def solve_real_sparse(matrix, rhs):
    return _solve_real(matrix, rhs, 'nodalab_solve_sparse_f64_v1')


def solve_real_dense(matrix, rhs):
    return _solve_real(matrix, rhs, 'nodalab_solve_dense_f64_v1')


class NativeComplexFactor:
    dtype = np.complex128

    def __init__(self, handle, free, solve, size):
        self._handle = handle
        self._finalize = finalize(self, free, handle)
        self._solve = solve
        self._size = size

    def solve(self, rhs):
        rhs = np.ascontiguousarray(rhs, dtype=self.dtype)
        if rhs.shape != (self._size,):
            raise ValueError('Right-hand side has the wrong size')
        result = np.empty_like(rhs)
        if not self._solve(self._handle, rhs.ctypes.data, result.ctypes.data):
            raise np.linalg.LinAlgError('Rust LU rejected the solution')
        return result


def factor_complex_sparse(matrix):
    if (not isinstance(matrix, np.ndarray) or matrix.ndim != 2
            or matrix.shape[0] != matrix.shape[1]):
        return None
    factor = _kernel('nodalab_factor_sparse_c64_v1', (_SIZE, _POINTER), _POINTER)
    solve = _kernel('nodalab_solve_sparse_c64_v1', (_POINTER, _POINTER, _POINTER), ct.c_bool)
    free = _kernel('nodalab_free_sparse_c64_v1', (_POINTER,), None)
    matrix = np.ascontiguousarray(matrix, dtype=np.complex128)
    handle = factor(len(matrix), matrix.ctypes.data)
    if handle is None:
        return None
    return NativeComplexFactor(handle, free, solve, len(matrix))


class NativeRealFactor(NativeComplexFactor):
    dtype = np.float64


def factor_real_dense(matrix):
    if matrix.ndim != 2 or matrix.shape[0] != matrix.shape[1]:
        return None
    factor = _kernel('nodalab_factor_dense_f64_v1', (_SIZE, _POINTER), _POINTER)
    solve = _kernel('nodalab_solve_dense_factor_f64_v1', (_POINTER, _POINTER, _POINTER), ct.c_bool)
    free = _kernel('nodalab_free_dense_f64_v1', (_POINTER,), None)
    matrix = np.ascontiguousarray(matrix, dtype=np.float64)
    handle = factor(len(matrix), matrix.ctypes.data)
    if handle is None:
        return None
    return NativeRealFactor(handle, free, solve, len(matrix))
