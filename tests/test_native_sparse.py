import numpy as np
import pytest

from nodalab.engine import Capacitor, MNASolver, Resistor, VoltageSourceAC, mna
from nodalab.engine.native_sparse import NativeComplexFactor, factor_complex_sparse, solve_real_sparse


def test_sparse_lu_updates_numeric_values_and_structure(monkeypatch):
    size = 130
    matrix = np.diag(np.full(size, 3.0))
    matrix[np.arange(1, size), np.arange(size - 1)] = -0.25
    # A zero diagonal entry forces a row pivot.
    matrix[0, 0], matrix[0, 1], matrix[1, 0] = 0, 2, 2
    rhs = np.arange(size, dtype=float)
    matrices = [matrix, matrix * 2, matrix.copy()]
    matrices[-1][0, -1] = -0.3
    reference = [np.linalg.solve(matrix, rhs) for matrix in matrices]

    def no_fallback(*args):
        pytest.fail('An eligible sparse system used dense LU')

    monkeypatch.setattr(mna, 'solve_real_dense', no_fallback)
    for matrix, expected in zip(matrices, reference):
        np.testing.assert_allclose(mna._solve_linear(matrix, rhs), expected,
                                   rtol=1e-12, atol=1e-12)


def test_singular_native_lu_reports_error():
    matrix = np.eye(130)
    matrix[0, :2] = (1, 1)
    matrix[1, :2] = (2, 2)
    rhs = np.ones(len(matrix))
    assert solve_real_sparse(matrix, rhs) is None
    complex_matrix = matrix.astype(complex)
    factor = factor_complex_sparse(complex_matrix)
    if factor is not None:
        with pytest.raises(np.linalg.LinAlgError):
            factor.solve(rhs)
    with pytest.raises(np.linalg.LinAlgError, match='Singular'):
        mna._solve_linear(matrix, rhs)

    solver = MNASolver()
    with pytest.raises(np.linalg.LinAlgError):
        solver._solve_ac_matrix((), 1.0, complex_matrix, rhs)
    assert not solver._lu_cache


def test_ac_factor_cache_reuses_native_lu_and_invalidates_when_values_change():
    parts = [VoltageSourceAC('Vin', 'in', '0', 1, 1000, phase_deg=17)]
    for index in range(128):
        node = f'n{index}'
        parts.extend([Resistor(f'R{index}', 'in', node, 1000.0),
                      Capacitor(f'C{index}', node, '0', 1e-7)])

    solver = MNASolver()
    native = solver.solve_ac_single(parts, 1000)
    assert native['success'], native['error']
    (entry,) = solver._lu_cache.values()
    assert isinstance(entry, NativeComplexFactor)

    again = solver.solve_ac_single(parts, 1000)
    assert again['success'], again['error']
    assert list(solver._lu_cache.values()) == [entry]

    parts[1].R *= 2
    changed = solver.solve_ac_single(parts, 1000)
    assert changed['success'], changed['error']
    assert len(solver._lu_cache) == 2
    assert changed['voltages']['n0'] != pytest.approx(native['voltages']['n0'])
