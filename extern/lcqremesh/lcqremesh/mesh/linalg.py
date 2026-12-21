"""Sparse symmetric positive definite solves.

Blinder uses SciPy's sparse solver so the Weft runtime does not need scikit-sparse
or a SuiteSparse install. The systems are the power-field and refit matrices.
"""
from __future__ import annotations

import scipy.sparse as sp
import scipy.sparse.linalg as spla


def spd_solve(matrix, rhs):
    """Solve `matrix x = rhs` for a sparse symmetric positive definite matrix."""
    return spla.spsolve(sp.csc_matrix(matrix), rhs)
