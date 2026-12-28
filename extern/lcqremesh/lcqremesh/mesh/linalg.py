"""Sparse symmetric positive definite solves.

CHOLMOD is used when scikit-sparse is installed. Otherwise SciPy's sparse solver
covers the power-field and refit systems, so the Weft runtime needs no extra wheel.
"""
from __future__ import annotations

import scipy.sparse as sp
import scipy.sparse.linalg as spla


def spd_solve(matrix, rhs):
    """Solve `matrix x = rhs` for a sparse symmetric positive definite matrix."""
    matrix = sp.csc_matrix(matrix)
    try:
        from sksparse.cholmod import cho_factor
    except ImportError:
        return spla.spsolve(matrix, rhs)
    return cho_factor(matrix).solve(rhs)
