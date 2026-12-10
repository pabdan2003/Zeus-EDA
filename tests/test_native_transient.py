import time

import numpy as np

from nodalab.engine.native_transient import run_transient


def test_native_transient_suspends_inside_a_newton_step():
    x = np.array([0.0])
    prepared, solves, accepted = [], [], []

    def solve(t, dt, iterate, integration):
        solves.append((t, dt, float(iterate[0]), integration))
        if len(solves) == 1:
            time.sleep(0.07)  # Exceed the budget during the first Newton solve.
        return np.array([1.0])

    options = dict(
        start=0.0, duration=0.1, dt=0.1, dt_min=0.01, dt_max=0.1, nodes=1,
        max_steps=1, nonlinear=True, max_nr=5, nr_tol=1e-8, estimate_lte=True,
        tol_abs=1e-6, tol_rel=1e-3, prepare=lambda solution: prepared.append(solution[0]),
        solve=solve, accept=lambda t, dt, solution: accepted.append((t, solution[0])),
    )

    error, pending = run_transient(x, deadline=time.perf_counter() + 0.05,
                                   pending=None, **options)
    assert error is None and pending['nr_done'] == 1
    assert prepared == [0.0] and not accepted
    np.testing.assert_array_equal(x, [0.0])

    assert run_transient(x, deadline=None, pending=pending, **options) == (None, None)
    assert prepared == [0.0] and accepted == [(0.1, 1.0)]
    assert solves == [(0.1, 0.1, 0.0, 'trapezoidal'), (0.1, 0.1, 1.0, 'trapezoidal'),
                      (0.1, 0.1, 1.0, 'backward_euler')]
    np.testing.assert_array_equal(x, [1.0])
