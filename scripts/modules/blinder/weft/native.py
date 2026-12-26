# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""ctypes loader for the Weft fast_raster shared library."""

from __future__ import annotations

import ctypes
import os

import numpy as np

from .paths import fast_raster_path

_LIB = None


def load_fast_raster():
    global _LIB
    if _LIB is None:
        lib = ctypes.CDLL(str(fast_raster_path()))
        lib.rasterize_views.argtypes = [
            ctypes.POINTER(ctypes.c_float),
            ctypes.POINTER(ctypes.c_float),
            ctypes.POINTER(ctypes.c_int32),
            ctypes.c_int,
            ctypes.c_int,
            ctypes.POINTER(ctypes.c_float),
            ctypes.POINTER(ctypes.c_float),
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_float,
            ctypes.POINTER(ctypes.c_uint8),
            ctypes.POINTER(ctypes.c_int32),
            ctypes.POINTER(ctypes.c_float),
        ]
        lib.rasterize_views.restype = None
        _LIB = lib
    return _LIB


def rasterize_views(vertices, normals, triangles, cam_dirs, cam_ups, height, width, ortho_scale=1.05):
    """Rasterize orthographic views. Returns (rgb, face_id, ndv)."""
    V = np.ascontiguousarray(vertices, dtype=np.float32)
    VN = np.ascontiguousarray(normals, dtype=np.float32)
    T = np.ascontiguousarray(triangles, dtype=np.int32)
    dirs = np.ascontiguousarray(cam_dirs, dtype=np.float32)
    ups = np.ascontiguousarray(cam_ups, dtype=np.float32)
    views = int(dirs.shape[0])
    rgb = np.zeros((views, height, width, 3), dtype=np.uint8)
    fid = np.full((views, height, width), -1, dtype=np.int32)
    ndv = np.zeros((views, height, width), dtype=np.float32)
    threads = os.environ.get("BLINDER_WEFT_RASTER_THREADS") or os.environ.get("OMP_NUM_THREADS")
    if threads:
        os.environ["OMP_NUM_THREADS"] = str(threads)
    load_fast_raster().rasterize_views(
        V.ctypes.data_as(ctypes.POINTER(ctypes.c_float)),
        VN.ctypes.data_as(ctypes.POINTER(ctypes.c_float)),
        T.ctypes.data_as(ctypes.POINTER(ctypes.c_int32)),
        int(V.shape[0]),
        int(T.shape[0]),
        dirs.ctypes.data_as(ctypes.POINTER(ctypes.c_float)),
        ups.ctypes.data_as(ctypes.POINTER(ctypes.c_float)),
        views,
        int(height),
        int(width),
        float(ortho_scale),
        rgb.ctypes.data_as(ctypes.POINTER(ctypes.c_uint8)),
        fid.ctypes.data_as(ctypes.POINTER(ctypes.c_int32)),
        ndv.ctypes.data_as(ctypes.POINTER(ctypes.c_float)),
    )
    return rgb, fid, ndv
