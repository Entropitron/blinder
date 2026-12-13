# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Area-filtered KTX2 levels for glTF textures."""

import numpy as np


def _halve(samples, axis):
    """For 2n+1 texels each footprint spans three texels with varying weights."""
    src = samples.swapaxes(0, axis)
    size = len(src)
    if size == 1:
        return samples
    if size % 2 == 0:
        result = (src[::2] + src[1::2]) * 0.5
    else:
        n = size // 2
        i = np.arange(n, dtype=np.float32)[:, None, None]
        result = (src[:-1:2] * (n - i) + src[1::2] * n + src[2::2] * (i + 1)) / size
    return result.swapaxes(0, axis)


def mip_chain(base, is_data, is_normal):
    """Pack base first. Keep filtered values in float until writing each level."""
    levels = [base.ravel()]
    current = base.astype(np.float32)
    current /= 255
    alpha = base.shape[2] == 4
    rgb = current[:, :, :3]
    if is_normal:
        rgb *= 2
        rgb -= 1
    elif not is_data:
        codes = np.arange(256, dtype=np.float32) / 255
        linear = np.where(codes <= 0.04045, codes / 12.92, ((codes + 0.055) / 1.055) ** 2.4)
        rgb[:] = linear[base[:, :, :3]]
        if alpha:
            rgb *= current[:, :, 3:]
    del rgb
    while current.shape[:2] != (1, 1):
        current = _halve(_halve(current, 1), 0)
        output = current.copy()
        rgb = output[:, :, :3]
        if is_normal:
            lengths = np.linalg.norm(rgb, axis=2, keepdims=True)
            # Opposing directions can cancel within the 8-bit input precision.
            valid = lengths > 2 / 255
            np.divide(rgb, lengths, out=rgb, where=valid)
            rgb[~valid[:, :, 0]] = (0, 0, 1)
            rgb[:] = rgb * 0.5 + 0.5
        elif not is_data:
            if alpha:
                coverage = current[:, :, 3:]
                np.divide(rgb, coverage, out=rgb, where=coverage > 0)
            rgb[:] = np.where(rgb <= 0.0031308, rgb * 12.92, 1.055 * rgb ** (1 / 2.4) - 0.055)
        levels.append(np.clip(np.rint(output * 255), 0, 255).astype(np.uint8).ravel())
    return np.concatenate(levels)
