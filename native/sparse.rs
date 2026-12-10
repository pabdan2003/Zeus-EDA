use crate::dense::DenseLu;
use faer::{
    MatMut, c64,
    linalg::solvers::Solve,
    sparse::{SparseColMatRef, SymbolicSparseColMatRef, linalg::solvers::{Lu, SymbolicLu}},
    traits::ComplexField,
};
use std::{
    cell::RefCell,
    ops::{AddAssign, Mul, Sub},
    panic::{AssertUnwindSafe, catch_unwind},
    ptr, slice,
};

struct Pattern {
    cols: Vec<u32>,
    rows: Vec<u32>,
    analysis: SymbolicLu<u32>,
}

thread_local! {
    // Reuse the last sparsity pattern on each solver thread. Numeric values
    // and pivoting are recomputed for every new matrix.
    static LAST_PATTERN: RefCell<Option<Pattern>> = const { RefCell::new(None) };
}

struct Factor<T: ComplexField> {
    cols: Vec<u32>,
    rows: Vec<u32>,
    values: Vec<T>,
    lu: Lu<u32, T>,
}

impl<T> Factor<T>
where
    T: ComplexField<Real = f64> + Copy + AddAssign + Mul<Output = T> + Sub<Output = T>,
{
    fn new(n: usize, dense: &[T]) -> Option<Self> {
        let mut cols = vec![0u32; n + 1];
        let mut entries = Vec::new();
        let max_nonzeros = if n >= 128 { dense.len() / 10 } else { dense.len() };
        // NODALAB stamps into a row-major matrix. Scanning it in order avoids
        // strided reads, then the column offsets place entries into CSC.
        for (row, values) in dense.chunks_exact(n).enumerate() {
            for (col, &value) in values.iter().enumerate() {
                if value != T::zero_impl() {
                    if entries.len() >= max_nonzeros || !T::is_finite_impl(&value) {
                        return None;
                    }
                    entries.push((row as u32, col, value));
                    cols[col + 1] += 1;
                }
            }
        }
        if entries.len() > i32::MAX as usize || cols[1..].contains(&0) {
            return None;
        }
        for col in 1..=n {
            cols[col] += cols[col - 1];
        }
        let mut positions = cols[..n].to_vec();
        let mut rows = vec![0u32; entries.len()];
        let mut values = vec![T::zero_impl(); entries.len()];
        for (row, col, value) in entries {
            let index = positions[col] as usize;
            rows[index] = row;
            values[index] = value;
            positions[col] += 1;
        }

        let pattern = SymbolicSparseColMatRef::new_checked(n, n, &cols, None, &rows);
        let symbolic = LAST_PATTERN.with_borrow_mut(|last| {
            if let Some(last) = last {
                if last.cols == cols && last.rows == rows {
                    return Some(last.analysis.clone());
                }
            }
            let analysis = SymbolicLu::try_new(pattern).ok()?;
            *last = Some(Pattern { cols: cols.clone(), rows: rows.clone(), analysis: analysis.clone() });
            Some(analysis)
        })?;
        let lu = Lu::try_new_with_symbolic(symbolic, SparseColMatRef::new(pattern, &values)).ok()?;
        Some(Self { cols, rows, values, lu })
    }

    fn solve(&self, rhs: &[T], x: &mut [T]) -> bool {
        let n = rhs.len();
        x.copy_from_slice(rhs);
        self.lu.solve_in_place(MatMut::from_column_major_slice_mut(x, n, 1));

        // A failed or ill-conditioned solve must not silently deliver invalid
        // samples. Check the componentwise backward error before using it.
        let mut ax = vec![T::zero_impl(); n];
        let mut scale: Vec<_> = rhs.iter().map(T::abs1_impl).collect();
        for (col, &value) in x.iter().enumerate() {
            if !T::is_finite_impl(&value) {
                return false;
            }
            for index in self.cols[col] as usize..self.cols[col + 1] as usize {
                let row = self.rows[index] as usize;
                let product = self.values[index] * value;
                ax[row] += product;
                scale[row] += T::abs1_impl(&product);
            }
        }
        ax.iter().zip(rhs).zip(scale).all(|((&a, &b), scale)| {
            scale.is_finite() && T::abs1_impl(&(a - b)) <= 1e-12 + 1e-9 * scale
        })
    }
}

fn valid_dimension(n: usize) -> bool {
    n > 0 && n <= i32::MAX as usize && n.checked_mul(n).is_some()
}

/// # Safety
/// For `n` equations, matrix, rhs and output are valid distinct buffers of
/// `n*n`, `n`, and `n` entries respectively.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn nodalab_solve_sparse_f64_v1(
    n: usize, matrix: *const f64, rhs: *const f64, output: *mut f64,
) -> bool {
    if !valid_dimension(n) || matrix.is_null() || rhs.is_null() || output.is_null() {
        return false;
    }
    catch_unwind(AssertUnwindSafe(|| {
        // SAFETY: buffers are supplied by the Python bridge.
        let (matrix, rhs, output) = unsafe {
            (slice::from_raw_parts(matrix, n * n),
             slice::from_raw_parts(rhs, n), slice::from_raw_parts_mut(output, n))
        };
        Factor::new(n, matrix).is_some_and(|factor| factor.solve(rhs, output))
    })).unwrap_or(false)
}

enum ComplexLu {
    Sparse(Factor<c64>),
    Dense(DenseLu<c64>),
}

pub struct ComplexFactor {
    n: usize,
    lu: ComplexLu,
}

/// # Safety
/// `matrix` is a valid row-major buffer of `n*n` complex128 entries.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn nodalab_factor_sparse_c64_v1(
    n: usize, matrix: *const c64,
) -> *mut ComplexFactor {
    if !valid_dimension(n) || matrix.is_null() {
        return ptr::null_mut();
    }
    catch_unwind(|| {
        // SAFETY: the Python bridge supplies n*n complex entries.
        let matrix = unsafe { slice::from_raw_parts(matrix, n * n) };
        let lu = if n >= 128 {
            Factor::new(n, matrix).map(ComplexLu::Sparse)
        } else {
            None
        };
        lu.or_else(|| DenseLu::new(n, matrix).map(ComplexLu::Dense))
            .map_or(ptr::null_mut(), |lu| Box::into_raw(Box::new(ComplexFactor { n, lu })))
    }).unwrap_or(ptr::null_mut())
}

/// # Safety
/// `factor` belongs to a live handle from this library. Each buffer has
/// the same number of complex entries as there are equations.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn nodalab_solve_sparse_c64_v1(
    factor: *const ComplexFactor, rhs: *const c64, output: *mut c64,
) -> bool {
    if factor.is_null() || rhs.is_null() || output.is_null() {
        return false;
    }
    catch_unwind(AssertUnwindSafe(|| {
        // SAFETY: the handle and buffers are retained by the Python bridge.
        let factor = unsafe { &*factor };
        let n = factor.n;
        let (rhs, output) = unsafe {
            (slice::from_raw_parts(rhs, n), slice::from_raw_parts_mut(output, n))
        };
        match &factor.lu {
            ComplexLu::Sparse(lu) => lu.solve(rhs, output),
            ComplexLu::Dense(lu) => lu.solve(rhs, output),
        }
    })).unwrap_or(false)
}

/// # Safety
/// `factor` is null or has been allocated by `nodalab_factor_sparse_c64_v1`
/// and is being freed for the first time.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn nodalab_free_sparse_c64_v1(factor: *mut ComplexFactor) {
    if !factor.is_null() {
        // SAFETY: the Python finalizer owns this allocation exactly once.
        drop(unsafe { Box::from_raw(factor) });
    }
}
