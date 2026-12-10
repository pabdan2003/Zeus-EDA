use faer::{MatMut, MatRef, linalg::solvers::{PartialPivLu, Solve}, traits::ComplexField};
use std::{panic::{AssertUnwindSafe, catch_unwind}, ptr, slice};

pub(crate) struct DenseLu<T: ComplexField>(PartialPivLu<T>);

impl<T: ComplexField + Copy> DenseLu<T> {
    pub(crate) fn new(n: usize, matrix: &[T]) -> Option<Self> {
        if matrix.iter().any(|v| !T::is_finite_impl(v)) {
            return None;
        }
        let lu = PartialPivLu::new(MatRef::from_row_major_slice(matrix, n, n));
        let upper = lu.U();
        if (0..n).any(|i| upper[(i, i)] == T::zero_impl() || !T::is_finite_impl(&upper[(i, i)])) {
            return None;
        }
        Some(Self(lu))
    }

    pub(crate) fn solve(&self, rhs: &[T], x: &mut [T]) -> bool {
        x.copy_from_slice(rhs);
        self.0.solve_in_place(MatMut::from_column_major_slice_mut(x, rhs.len(), 1));
        x.iter().all(T::is_finite_impl)
    }
}

pub struct RealFactor {
    n: usize,
    inner: DenseLu<f64>,
}

/// # Safety
/// Matrix is a valid row-major buffer of n*n f64 values.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn nodalab_factor_dense_f64_v1(n: usize, matrix: *const f64) -> *mut RealFactor {
    if n == 0 || matrix.is_null() || n.checked_mul(n).is_none() {
        return ptr::null_mut();
    }
    catch_unwind(|| {
        let values = unsafe { slice::from_raw_parts(matrix, n * n) };
        DenseLu::new(n, values).map_or(ptr::null_mut(), |inner| {
            Box::into_raw(Box::new(RealFactor { n, inner }))
        })
    }).unwrap_or(ptr::null_mut())
}

/// # Safety
/// Each buffer has factor.n entries and the factor handle is live.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn nodalab_solve_dense_factor_f64_v1(
    factor: *const RealFactor, rhs: *const f64, output: *mut f64,
) -> bool {
    if factor.is_null() || rhs.is_null() || output.is_null() {
        return false;
    }
    catch_unwind(AssertUnwindSafe(|| {
        let factor = unsafe { &*factor };
        let rhs = unsafe { slice::from_raw_parts(rhs, factor.n) };
        let output = unsafe { slice::from_raw_parts_mut(output, factor.n) };
        factor.inner.solve(rhs, output)
    })).unwrap_or(false)
}

/// # Safety
/// Factor is null or a valid handle being freed once.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn nodalab_free_dense_f64_v1(factor: *mut RealFactor) {
    if !factor.is_null() {
        drop(unsafe { Box::from_raw(factor) });
    }
}

/// # Safety
/// Buffers are distinct. Matrix has n*n f64 entries, rhs and output have n.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn nodalab_solve_dense_f64_v1(
    n: usize, matrix: *const f64, rhs: *const f64, output: *mut f64,
) -> bool {
    if n == 0 || matrix.is_null() || rhs.is_null() || output.is_null() || n.checked_mul(n).is_none() {
        return false;
    }
    catch_unwind(AssertUnwindSafe(|| {
        let matrix = unsafe { slice::from_raw_parts(matrix, n * n) };
        let rhs = unsafe { slice::from_raw_parts(rhs, n) };
        let output = unsafe { slice::from_raw_parts_mut(output, n) };
        DenseLu::new(n, matrix).is_some_and(|factor| factor.solve(rhs, output))
    })).unwrap_or(false)
}
